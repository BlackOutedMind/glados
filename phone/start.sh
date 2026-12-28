#!/data/data/com.termux/files/usr/bin/sh
# Keep her voice running. Termux:Boot starts this after a reboot, see install.sh.
cd "$(dirname "$(readlink -f "$0")")" || exit 1
termux-wake-lock
# Only one copy: the lock goes away with this process.
exec 9> .lock
flock -n 9 || { echo "Already running. Log: $PWD/voice.log"; exit 0; }
export ORT_DISABLE_TELEMETRY=1   # ONNX Runtime may report to Microsoft otherwise
[ -f .env ] && { set -a; . ./.env; set +a; }
while true; do
    tail -n 2000 voice.log > voice.log.old 2>/dev/null   # keep the log short
    mv voice.log.old voice.log 2>/dev/null
    python server.py >> voice.log 2>&1
    echo "Stopped, starting again in 5 seconds" >> voice.log
    sleep 5
done
