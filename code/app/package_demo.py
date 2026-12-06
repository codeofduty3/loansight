"""Copy the live serving snapshot, its model and the guidance index into code/app/demo for the Streamlit app.

    python code/app/package_demo.py --var-dir code/ai/var/synth --source synthetic
    python code/app/package_demo.py --var-dir code/ai/var --source fannie_mae \
        --description "Fannie Mae SF Loan Performance, 20% sample, 2019Q1 + 2020Q1"
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
AI_DIR = APP_DIR.parent / "ai"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--var-dir", type=Path, default=AI_DIR / "var")
    p.add_argument("--rag-dir", type=Path, default=AI_DIR / "var" / "rag")
    p.add_argument("--source", choices=["synthetic", "fannie_mae"], required=True)
    p.add_argument("--description", default="")
    p.add_argument("--out", type=Path, default=APP_DIR / "demo")
    a = p.parse_args()

    ptr = json.loads((a.var_dir / "serving" / "current.json").read_text())
    rag = json.loads((a.rag_dir / "current.json").read_text())
    if a.out.exists():
        shutil.rmtree(a.out)
    (a.out / "serving").mkdir(parents=True)
    shutil.copy2(a.var_dir / "serving" / ptr["path"], a.out / "serving" / ptr["path"])
    (a.out / "serving" / "current.json").write_text(json.dumps(ptr, indent=2))
    shutil.copytree(a.var_dir / "models" / ptr["model_version"], a.out / "models" / ptr["model_version"])
    if (a.var_dir / "models" / "champion.json").exists():
        shutil.copy2(a.var_dir / "models" / "champion.json", a.out / "models" / "champion.json")
    shutil.copytree(a.rag_dir / rag["dir"], a.out / "rag" / rag["dir"])
    (a.out / "rag" / "current.json").write_text(json.dumps(rag, indent=2))
    (a.out / "demo_info.json").write_text(json.dumps(
        {"source": a.source, "description": a.description, "data_version": ptr["data_version"],
         "model_version": ptr["model_version"], "corpus_version": rag["corpus_version"]}, indent=2))
    size = sum(f.stat().st_size for f in a.out.rglob("*") if f.is_file()) / 1e6
    print(f"packaged snapshot {ptr['data_version']} / model {ptr['model_version']} / corpus "
          f"{rag['corpus_version']} into {a.out} ({size:.1f} MB)")


if __name__ == "__main__":
    main()
