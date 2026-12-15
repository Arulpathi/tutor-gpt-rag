import fs from "node:fs";
import path from "node:path";

const ROOT_SAMPLES = path.resolve(process.cwd(), "../data/samples");
const FRONTEND_SAMPLES = path.resolve(process.cwd(), "samples");
const REQUIRED_FILES = [
  "cs204_lecture_notes.pdf",
  "cs204_syllabus.pdf",
  "cs204_benchmark_guide.pdf",
  "untrusted_injection_sample.pdf",
];

// When built from monorepo (local/Git deploy), mirror data/samples -> frontend/samples.
// When deployed standalone with only frontend/ uploaded, verify frontend/samples already exists.
if (fs.existsSync(ROOT_SAMPLES)) {
  fs.mkdirSync(FRONTEND_SAMPLES, { recursive: true });
  for (const filename of REQUIRED_FILES) {
    fs.copyFileSync(path.join(ROOT_SAMPLES, filename), path.join(FRONTEND_SAMPLES, filename));
  }
}

for (const filename of REQUIRED_FILES) {
  const dest = path.join(FRONTEND_SAMPLES, filename);
  if (!fs.existsSync(dest)) {
    throw new Error(`Missing synthetic sample corpus PDF required for /api/demo: ${dest}`);
  }
}
