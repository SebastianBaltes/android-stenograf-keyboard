#!/usr/bin/env python3
"""Misst Stufe 2 gegen die gespeicherte Testmenge.

Nimmt die Rohtranskripte aus recordings/, jagt sie durch die semantische
Stufe und stellt vorher/nachher samt Latenz gegenueber. Mit --model laesst
sich dasselbe Material gegen mehrere Modelle fahren.

  python3 evaluate.py --model qwen3:8b --model gemma3:4b
"""

import argparse
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import semantic

RECORD_DIR = os.environ.get("STENO_RECORDINGS",
                            os.path.join(os.path.dirname(os.path.abspath(__file__)), "recordings"))


def load_cases():
    cases = []
    for f in sorted(glob.glob(os.path.join(RECORD_DIR, "*.json"))):
        d = json.load(open(f, encoding="utf-8"))
        raw = d.get("raw_text") or d.get("text", "")
        if raw.strip():
            cases.append({"id": os.path.basename(f)[:15], "raw": raw,
                          "audio_s": d.get("timing", {}).get("audio_s", 0),
                          "note": d.get("note", "")})
    return cases


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", action="append", default=[])
    ap.add_argument("--glossary", default="")
    ap.add_argument("--text", help="einzelnen Text statt der Testmenge pruefen")
    args = ap.parse_args()

    models = args.model or [semantic.DEFAULT_MODEL]
    glossary = args.glossary
    if not glossary:
        gp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "glossary.txt")
        if os.path.exists(gp):
            glossary = " ".join(open(gp, encoding="utf-8").read().split())

    cases = [{"id": "cli", "raw": args.text, "audio_s": 0, "note": ""}] if args.text else load_cases()
    if not cases:
        print(f"keine Testfaelle in {RECORD_DIR}"); return

    for model in models:
        print(f"\n{'='*70}\nMODELL {model}\n{'='*70}")
        total = 0.0
        for c in cases:
            r = semantic.polish(c["raw"], glossary=glossary, model=model)
            total += r["llm_s"]
            print(f"\n--- {c['id']}  ({c['audio_s']}s Audio, LLM {r['llm_s']}s"
                  f"{', ' + str(r.get('eval_tokens')) + ' tok' if r.get('eval_tokens') else ''})")
            if r.get("error"):
                print(f"    FEHLER: {r['error']}")
            print(f"  ROH : {c['raw']}")
            print(f"  NEU : {r['text']}")
        print(f"\n{model}: {len(cases)} Faelle, {total:.2f}s gesamt, "
              f"{total/len(cases):.2f}s im Schnitt")


if __name__ == "__main__":
    main()
