#!/bin/bash
# start_vllm.sh — starts the model server on a shared GPU server.
#
# Usage, from inside a tmux session:
#     bash start_vllm.sh                                 Qwen3-4B, GPU 0, port 8010
#     bash start_vllm.sh 2                               Qwen3-4B, GPU 2
#     bash start_vllm.sh 3 Qwen/Qwen3-8B 8011 0.5        Qwen3-8B, GPU 3, port 8011
#
# The arguments are GPU, model, port, and fraction of the card to reserve. The
# last two only need changing when a second server runs beside the first: two
# vLLM processes cannot share a port, and an 8B model at bf16 is about 16 GB,
# which does not fit in the 0.3 (roughly 15 GB) that suits the 4B one.
#
# Check nvidia-smi first to see which GPU is free.
# Stop the server with Ctrl+C.

GPU=${1:-0}
MODEL=${2:-Qwen/Qwen3-4B}
PORT=${3:-8010}
UTIL=${4:-0.3}

cd ~/mnt/nlp-agent || { echo "cannot find ~/mnt/nlp-agent"; exit 1; }

source venv/bin/activate     # the Python environment with vLLM in it
source env.sh                # SEOUL_DB, HF_HOME, CPATH, AGENT_* and so on

# Two settings this machine needs:
#
# flashinfer ships as two packages whose versions disagree (0.7.0.post1 and
# 0.6.12) and it refuses to load unless the check is bypassed.
export FLASHINFER_DISABLE_VERSION_CHECK=1
#
# flashinfer's sampler compiles CUDA kernels on first use and passes
# --compress-mode=size, which this machine's older nvcc rejects. vLLM's own
# sampler does the same job without compiling anything.
export VLLM_USE_FLASHINFER_SAMPLER=0

echo "Starting $MODEL on GPU $GPU, serving at http://127.0.0.1:$PORT"
echo "The agent reaches it with  export AGENT_BASE_URL=http://127.0.0.1:$PORT/v1"
echo "                           export AGENT_MODEL=$MODEL"
echo "Wait for 'Application startup complete', then press Ctrl+B then D to leave it running."
echo

# --host 127.0.0.1   this machine only, so no firewall port is needed
# --port 8010        8000 may be in use on a shared server
# --gpu-memory-...   0.3 is about 15 GB of the 49 GB card: plenty for a 4B
#                    model, and leaves the rest for other jobs
# --max-model-len    32768, Qwen3-4B's native length. Was 8192, on the grounds
#                    that the longest input seen was 1,161 tokens — but the whole
#                    conversation is resent every turn, and with MAX_TURNS now 20
#                    a multi-query question can run long. The spare KV cache is
#                    cheap at 0.3 utilisation; a run failing mid-way is not.
#                    At 16384, T2-11 reached 16,385 and the server
#                    refused the request. agent4.py's CONTEXT_LIMIT must be kept
#                    equal to whatever this says, or its warning is meaningless.
# --enforce-eager    skips torch.compile, which hung on this machine. Costs
#                    some speed; remove it later if startup becomes reliable.
#
# Determinism. Two identical 17-question runs differed on 15 of the
# 17, at temperature 0, one request at a time. Prefix caching and chunked prefill
# can change the order of the floating-point work, which can flip a near-tied
# token. The options --no-enable-prefix-caching and --no-enable-chunked-prefill
# were the determinism attempt. They are not in the command below.
# To test them, first check that this vLLM version accepts them:
#     vllm serve --help | grep -E "prefix-caching|chunked-prefill"
CUDA_VISIBLE_DEVICES=$GPU vllm serve "$MODEL" \
  --host 127.0.0.1 \
  --port "$PORT" \
  --gpu-memory-utilization "$UTIL" \
  --max-model-len 32768 \
  --enforce-eager 2>&1 | tee ~/mnt/vllm-$PORT.log   # per port: two servers
                                                    # would otherwise interleave
                                                    # into one unreadable file
