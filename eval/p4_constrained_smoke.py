"""Isolated P4 capacity verification using synthetic data and no external LLM."""
import io
import json
import random
import time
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
MAX_BYTES = 2 * 1024 * 1024


def synthetic_pdf(seed: int) -> bytes:
    """Twenty pages, about 420 simple tokens/page, near the byte cap."""
    rng = random.Random(seed)
    pic = Image.frombytes("RGB", (720, 720), rng.randbytes(720 * 720 * 3))
    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=letter, pageCompression=1)
    words = (
        "data system model search score vector rank page source proof "
        "term word text query result chunk learn study test method"
    ).split()
    for page in range(20):
        if page == 0:
            pdf.drawImage(ImageReader(pic), 40, 620, width=110, height=110)
        block = pdf.beginText(40, 600)
        block.setFont("Helvetica", 8)
        block.textLine(f"Study reference {seed} page {page+1}. Reciprocal rank fusion uses smoothing constant sixty.")
        for _ in range(20):
            block.textLine(" ".join(rng.choices(words, k=21)))
        pdf.drawText(block)
        pdf.showPage()
    pdf.save()
    data = out.getvalue()
    assert 1_500_000 <= len(data) <= MAX_BYTES, len(data)
    return data


def check(response: httpx.Response, expected: int) -> dict:
    assert response.status_code == expected, (response.status_code, response.text[:500])
    return response.json()


def timed(label, call, status):
    t = time.monotonic()
    result = check(call(), status)
    print(json.dumps({"step": label, "seconds": round(time.monotonic() - t, 2), "status": status}), flush=True)
    return result


def main():
    with httpx.Client(base_url=BASE, headers=HEADERS, timeout=150) as client:
        caps = check(client.get("/api/v1/sessions/capabilities"), 200)
        assert caps["personal_workspace_enabled"] is True
        assert caps["personal_limits"]["max_pdf_pages"] == 20
        assert caps["personal_limits"]["max_chunks_per_doc"] == 40
        assert caps["personal_limits"]["max_upload_bytes"] == MAX_BYTES
        session = timed("personal session", lambda: client.post("/api/v1/sessions", json={"mode": "personal"}), 201)
        # CI is HTTP loopback; forward server-issued Secure cookie explicitly, without logging it.
        client.headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in client.cookies.items())
        client.headers["X-CSRF-Token"] = session["csrf_token"]
        doc_ids = []
        for i in range(2):
            data = synthetic_pdf(i + 1)
            print(json.dumps({"synthetic_pdf_bytes":len(data), "pages":20}), flush=True)
            doc = timed(
                f"upload {i+1}",
                lambda: client.post("/api/v1/documents", files={"file": (f"study-{i+1}.pdf", data, "application/pdf")}),
                201,
            )
            assert doc["page_count"] == 20 and doc["chunk_count"] == 40, doc
            doc_ids.append(doc["id"])
            if i == 0:
                indexed = timed("cold index of 40 chunks", lambda: client.post(f"/api/v1/documents/{doc_ids[-1]}/index"), 200)
            else:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(client.post, f"/api/v1/documents/{doc_ids[-1]}/index")
                    observed = False
                    deadline = time.monotonic() + 15
                    while not future.done() and time.monotonic() < deadline:
                        info = check(client.get(f"/api/v1/documents/{doc_ids[-1]}"), 200)
                        if info["status"] == "indexing":
                            observed = True
                            break
                        time.sleep(0.2)
                    assert observed, "Could not observe overlapping index workload"
                    blocked = client.post("/api/v1/retrieval/search", json={"query":"smoothing constant","document_ids":[doc_ids[0]],"top_k":3})
                    assert blocked.status_code == 503, (blocked.status_code, blocked.text[:300])
                    print("Concurrent retrieval safely rejected (503)", flush=True)
                    indexed = check(future.result(), 200)
            assert indexed["status"] == "ready", indexed
            assert indexed["indexed_chunk_count"] == 40, indexed
        results = timed("hybrid retrieval over 80 chunks", lambda: client.post("/api/v1/retrieval/search", json={"query":"What is the reciprocal rank fusion smoothing constant?", "retrieval_mode":"hybrid","top_k":5}), 200)
        assert results["results"], results
        for i in range(5):
            timed(f"fake AI question {i+1}", lambda: client.post("/api/v1/chat", json={"query": "What is the smoothing constant in reciprocal rank fusion?"}), 200)
        blocked = client.post("/api/v1/chat", json={"query":"What is the smoothing constant?"})
        assert blocked.status_code == 429, (blocked.status_code, blocked.text[:300])
        assert check(client.get("/api/v1/sessions/current"), 200)["ai_questions_used"] == 5
        print("PASS: personal workspace max-page and max-chunk workflow; no external LLM", flush=True)


if __name__ == "__main__":
    main()
