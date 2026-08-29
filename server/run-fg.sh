#!/bin/bash
# Startet den Dienst im Vordergrund -- fuer systemd, das den Prozess selbst
# ueberwacht und bei einem Absturz neu startet. run.sh bleibt fuer den Start
# von Hand aus einer SSH-Sitzung.
cd "$(dirname "$0")"
# CTranslate2 findet cuBLAS/cuDNN nur ueber diesen Pfad -- die pip-Wheels
# legen die .so-Dateien unter site-packages/nvidia/ ab, nicht im Systempfad.
CUDA_LIBS=$(echo "$PWD"/.venv/lib/python*/site-packages/nvidia/*/lib | tr ' ' ':')
export LD_LIBRARY_PATH="$CUDA_LIBS${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export STENO_TOKEN="$(cat .token)"
exec .venv/bin/python asr_server.py
