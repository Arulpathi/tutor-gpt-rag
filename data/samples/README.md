# Synthetic Digital PDF Test Corpus

## Provenance

All PDFs in `data/samples/` are **100% synthetic**, generated reproducibly from `scripts/generate_synthetic_corpus.py` using `reportlab`. No external datasets, real student records, institutional data, or copyrighted course materials are included.

## Included Files

1. `cs204_lecture_notes.pdf` (4 pages): Fictional technical lecture notes for `CS204-FICT` covering ingestion boundaries, BM25 vs. dense retrieval, a comparison table, citation verification, refusal semantics, and RRF scoring.
2. `cs204_syllabus.pdf` (2 pages): Fictional course syllabus (`CS204-FICT`, prerequisite `CS101-FICT`, room `LAB-204B`) including a grading breakdown table and weekly schedule.
3. `untrusted_injection_sample.pdf` (2 pages): Benign Page 1 lab notes paired with a Page 2 synthetic prompt-injection payload fixture for future P1B/P2 security testing.

## Regenerating

```bash
python scripts/generate_synthetic_corpus.py
```
