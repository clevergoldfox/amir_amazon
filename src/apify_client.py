"""Cliente mínimo da API REST do Apify (trigger -> poll -> fetch dataset).

Referência HANDOFF §9:
  - Trigger: POST /v2/acts/{actor}/runs
  - Poll:    GET  /v2/actor-runs/{runId} -> data.status
  - Dataset: GET  /v2/datasets/{datasetId}/items

Erros transitórios de rede/Apify são repetidos com backoff (tenacity, §6.5).
"""
from __future__ import annotations

import logging
import time
from typing import Iterator

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

log = logging.getLogger("pipeline.apify")

_BASE = "https://api.apify.com/v2"

# Estados terminais de um run Apify.
_TERMINAL = {"SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"}

_RETRYABLE = (httpx.TransportError, httpx.HTTPStatusError)


class ApifyError(RuntimeError):
    pass


class ApifyClient:
    def __init__(self, token: str, *, timeout: float = 60.0):
        self._token = token
        self._client = httpx.Client(timeout=timeout)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "ApifyClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @retry(
        retry=retry_if_exception_type(_RETRYABLE),
        stop=stop_after_attempt(4),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        reraise=True,
    )
    def _request(self, method: str, url: str, **kwargs) -> httpx.Response:
        params = kwargs.pop("params", {}) or {}
        params["token"] = self._token
        resp = self._client.request(method, url, params=params, **kwargs)
        # 5xx e 429 são transitórios -> deixa o tenacity repetir.
        if resp.status_code >= 500 or resp.status_code == 429:
            resp.raise_for_status()
        return resp

    def start_run(self, actor_id: str, run_input: dict) -> str:
        """Dispara o actor e retorna o runId."""
        url = f"{_BASE}/acts/{actor_id}/runs"
        resp = self._request("POST", url, json=run_input)
        if resp.status_code not in (200, 201):
            raise ApifyError(f"start_run falhou: {resp.status_code} {resp.text[:300]}")
        data = resp.json().get("data", {})
        run_id = data.get("id")
        if not run_id:
            raise ApifyError(f"runId ausente na resposta: {resp.text[:300]}")
        log.info("actor %s iniciado, runId=%s", actor_id, run_id)
        return run_id

    def get_run(self, run_id: str) -> dict:
        resp = self._request("GET", f"{_BASE}/actor-runs/{run_id}")
        if resp.status_code != 200:
            raise ApifyError(f"get_run falhou: {resp.status_code} {resp.text[:300]}")
        return resp.json().get("data", {})

    def wait_for_run(
        self, run_id: str, *, timeout_seconds: int, poll_interval: float = 5.0
    ) -> dict:
        """Faz polling até o run atingir estado terminal ou estourar o timeout."""
        deadline = time.monotonic() + timeout_seconds
        while True:
            data = self.get_run(run_id)
            status = data.get("status")
            if status in _TERMINAL:
                log.info("run %s terminou com status=%s", run_id, status)
                return data
            if time.monotonic() > deadline:
                raise ApifyError(
                    f"timeout ({timeout_seconds}s) aguardando run {run_id}; "
                    f"último status={status}"
                )
            time.sleep(poll_interval)

    def iter_dataset_items(
        self, dataset_id: str, *, page_size: int = 1000, limit: int | None = None
    ) -> Iterator[dict]:
        """Itera todos os itens do dataset, paginando via offset/limit."""
        offset = 0
        yielded = 0
        while True:
            page_limit = page_size
            if limit is not None:
                page_limit = min(page_size, limit - yielded)
                if page_limit <= 0:
                    return
            resp = self._request(
                "GET",
                f"{_BASE}/datasets/{dataset_id}/items",
                params={"offset": offset, "limit": page_limit, "clean": "true"},
            )
            if resp.status_code != 200:
                raise ApifyError(
                    f"dataset fetch falhou: {resp.status_code} {resp.text[:300]}"
                )
            items = resp.json()
            if not items:
                return
            for it in items:
                yield it
                yielded += 1
            if len(items) < page_limit:
                return
            offset += len(items)
