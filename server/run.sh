#!/bin/bash
# Startet den Stenograf-ASR-Dienst losgeloest von der SSH-Session.
cd "$(dirname "$0")"
PIDF=/tmp/steno.pid
if [ -f "$PIDF" ] && kill -0 "$(cat $PIDF)" 2>/dev/null; then
  kill "$(cat $PIDF)"; sleep 2
fi
# CTranslate2 findet cuBLAS/cuDNN nur ueber diesen Pfad -- die pip-Wheels
# legen die .so-Dateien unter site-packages/nvidia/ ab, nicht im Systempfad.
CUDA_LIBS=$(echo "$PWD"/.venv/lib/python*/site-packages/nvidia/*/lib | tr ' ' ':')
export LD_LIBRARY_PATH="$CUDA_LIBS${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export STENO_TOKEN="$(cat .token)"
setsid nohup .venv/bin/python asr_server.py > /tmp/steno-server.log 2>&1 < /dev/null &
echo $! > "$PIDF"
echo "pid $(cat $PIDF)"
