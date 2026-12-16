"""Run the P4.1 maximum synthetic workload against a constrained Docker backend."""

import io
import json
import random
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import httpx
from PIL import Image
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

BASE = "http://127.0.0.1:8000"
HEADERS = {
    "X-TutorGPT-Proxy-Secret": "ci-p4-capacity-proxy-secret-24-characters",
    "Origin": BASE,
    "Sec-Fetch-Site": "same-origin",
}
MAX_BYTES = 3 * 1024 * 1024
QUESTION = "What is the reciprocal rank fusion smoothing constant?"


def synthetic_pdf(seed: int) -> bytes:
    """Thirty pages, about 420 simple tokens/page, near the file byte cap."""
    rng = random.Random(seed)
    pic = Image.frombytes("RGB", (875, 875), rng.randbytes(875 * 875 * 3))
    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=letter, pageCompression=1)
    words = (
        "data system model search score vector rank page source proof "
        "term word text query result chunk learn study test method"
    ).split()
    for page in range(30):
        if page == 0:
            pdf.drawImage(ImageReader(pic), 40, 620, width=110, height=110)
        block = pdf.beginText(40, 600)
        block.setFont("Helvetica", 8)
        block.textLine(
            f"Study reference {seed} page {page + 1}. "
            "Reciprocal rank fusion uses smoothing constant sixty."
        )
        for _ in range(20):
            block.textLine(" ".join(rng.choices(words, k=21)))
        pdf.drawText(block)
        pdf.showPage()
    pdf.save()
    data = out.getvalue()
    assert 2_500_000 <= len(data) <= MAX_BYTES, len(data)
    return data


def check(response: httpx.Response, expected: int) -> dict:
    assert response.status_code == expected, (response.status_code, response.text[:500])
    return response.json()


def timed(label: str, call: Callable[[], httpx.Response], status: int) -> dict:
    started = time.monotonic()
    result = check(call(), status)
    print(
        json.dumps(
            {"step": label, "seconds": round(time.monotonic() - started, 2), "status": status}
        ),
        flush=True,
    )
    return result


def main() -> None:
    with httpx.Client(base_url=BASE, headers=HEADERS, timeout=150) as client:
        caps = check(client.get("/api/v1/sessions/capabilities"), 200)
        assert caps["personal_workspace_enabled"] is True
        assert caps["personal_limits"] == {
            "max_documents": 4,
            "max_upload_bytes": MAX_BYTES,
            "max_storage_bytes": 4 * MAX_BYTES,
            "max_pdf_pages": 30,
            "max_chunks_per_doc": 60,
            "ttl_seconds": 21600,
            "max_ai_questions": 10,
        }
        session = timed(
            "personal session",
            lambda: client.post("/api/v1/sessions", json={"mode": "personal"}),
            201,
        )
        # Loopback CI only: forward the Secure cookie without printing it.
        client.headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in client.cookies.items())
        client.headers["X-CSRF-Token"] = session["csrf_token"]
        doc_ids = []
        for i in range(4):
            data = synthetic_pdf(i + 1)
            filename = f"study-{i + 1}.pdf"
            print(json.dumps({"synthetic_pdf_bytes": len(data), "pages": 30}), flush=True)
            started = time.monotonic()
            doc = check(
                client.post(
                    "/api/v1/documents",
                    files={"file": (filename, data, "application/pdf")},
                ),
                201,
            )
            print(f"Upload {i + 1}: {time.monotonic() - started:.2f}s", flush=True)
            assert doc["page_count"] == 30 and doc["chunk_count"] == 60, doc
            doc_ids.append(doc["id"])
            index_url = f"/api/v1/documents/{doc['id']}/index"
            started = time.monotonic()
            if i != 1:
                indexed = check(client.post(index_url), 200)
            else:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(client.post, index_url)
                    observed = False
                    deadline = time.monotonic() + 15
                    while not future.done() and time.monotonic() < deadline:
                        if (
                            check(client.get(f"/api/v1/documents/{doc['id']}"), 200)["status"]
                            == "indexing"
                        ):
                            observed = True
                            break
                        time.sleep(0.2)
                    assert observed, "Could not observe overlapping indexing"
                    blocked = client.post(
                        "/api/v1/retrieval/search",
                        json={"query": QUESTION, "document_ids": [doc_ids[0]], "top_k": 3},
                    )
                    assert blocked.status_code == 503, blocked.status_code
                    print("Concurrent retrieval safely rejected (503)", flush=True)
                    indexed = check(future.result(), 200)
            duration = time.monotonic() - started
            print(f"Index {i + 1} (60 chunks): {duration:.2f}s", flush=True)
            assert duration < 120, duration
            assert indexed["status"] == "ready" and indexed["indexed_chunk_count"] == 60, indexed

        excess = client.post(
            "/api/v1/documents",
            files={"file": ("extra.pdf", synthetic_pdf(5), "application/pdf")},
        )
        assert (
            excess.status_code == 422 and excess.json()["error_code"] == "DOCUMENT_QUOTA_EXCEEDED"
        )
        results = timed(
            "hybrid retrieval over 240 chunks",
            lambda: client.post(
                "/api/v1/retrieval/search",
                json={"query": QUESTION, "retrieval_mode": "hybrid", "top_k": 5},
            ),
            200,
        )
        assert results["results"], results
        for i in range(10):
            timed(
                f"fake AI question {i + 1}",
                lambda: client.post("/api/v1/chat", json={"query": QUESTION}),
                200,
            )
        blocked = client.post("/api/v1/chat", json={"query": QUESTION})
        assert blocked.status_code == 429, blocked.status_code
        assert check(client.get("/api/v1/sessions/current"), 200)["ai_questions_used"] == 10
        print("PASS: 4 documents, 120 pages, 240 chunks, 10 questions; no external LLM", flush=True)


if __name__ == "__main__":
    main()
