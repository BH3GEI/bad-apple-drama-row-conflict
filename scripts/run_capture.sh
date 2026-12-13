#!/bin/bash
set -euo pipefail

# Usage: run_capture.sh <baba_file> <start_frame> <num_frames> <bit_us> <out_prefix> [pause_start] [pause_end]
BABA_FILE="$1"
START_FRAME="$2"
NUM_FRAMES="$3"
BIT_US="$4"
OUT_PREFIX="$5"
PAUSE_START="${6:--1}"
PAUSE_END="${7:--1}"

mkdir -p /opt/drama_sender /opt/drama_receiver /opt/drama_empty
cp "$BABA_FILE" /opt/drama_sender/input.baba
rm -f /opt/drama_receiver/"${OUT_PREFIX}.bin" /opt/drama_receiver/"${OUT_PREFIX}_cal.json"

# Compute shared wall-clock T_data_start = CLOCK_MONOTONIC_RAW + 18 seconds (zero IPC during run!)
START_NS=$(python3 -c 'import time; print(time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW) + 18_000_000_000)')
echo "[Orchestrator] Launching 2 isolated containers (Core 0 Sender vs Core 2 Receiver)"
echo "[Orchestrator] frames=${NUM_FRAMES} (start=${START_FRAME}), bit=${BIT_US}us, pause=[${PAUSE_START},${PAUSE_END}), data_start_ns=${START_NS}"

PAUSE_ARGS=""
if [ "$PAUSE_START" -ge 0 ] && [ "$PAUSE_END" -gt "$PAUSE_START" ]; then
    PAUSE_ARGS="--pause-start ${PAUSE_START} --pause-end ${PAUSE_END}"
fi

# Container S (Sender): isolated net/ipc/pid/uts/mount, private /dev/shm & /tmp, /opt/drama_receiver hidden by empty mount, pinned to Core 0 (cpu0)
unshare --net --ipc --pid --uts --mount --fork bash -c "
    mount --make-rprivate /
    mount -t tmpfs tmpfs /dev/shm
    mount -t tmpfs tmpfs /tmp
    mount --bind /opt/drama_empty /opt/drama_receiver
    exec taskset -c 0 /opt/drama_sender/drama_sender \
        --cpu 0 --input /opt/drama_sender/input.baba \
        --start-ns ${START_NS} --bit-us ${BIT_US} --frame-gap-us 2000 \
        ${PAUSE_ARGS}
" 2>/root/drama_exp/${OUT_PREFIX}_sender.log &
SPID=$!

sleep 0.2

# Container R (Receiver): isolated net/ipc/pid/uts/mount, private /dev/shm & /tmp, /opt/drama_sender hidden by empty mount, pinned to Core 2 (cpu4)
unshare --net --ipc --pid --uts --mount --fork bash -c "
    mount --make-rprivate /
    mount -t tmpfs tmpfs /dev/shm
    mount -t tmpfs tmpfs /tmp
    mount --bind /opt/drama_empty /opt/drama_sender
    exec taskset -c 4 /opt/drama_receiver/drama_receiver \
        --cpu 4 \
        --out-cap /opt/drama_receiver/${OUT_PREFIX}.bin \
        --out-cal /opt/drama_receiver/${OUT_PREFIX}_cal.json \
        --width 120 --height 90 \
        --start-frame ${START_FRAME} --num-frames ${NUM_FRAMES} \
        --start-ns ${START_NS} --bit-us ${BIT_US} --frame-gap-us 2000
" 2>/root/drama_exp/${OUT_PREFIX}_receiver.log &
RPID=$!

wait $RPID
R_RC=$?
wait $SPID
S_RC=$?

echo "[Orchestrator] Done! sender_rc=${S_RC}, receiver_rc=${R_RC}"
cat /root/drama_exp/${OUT_PREFIX}_sender.log
echo "---"
cat /root/drama_exp/${OUT_PREFIX}_receiver.log
