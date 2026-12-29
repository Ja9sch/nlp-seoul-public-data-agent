# Example settings. Copy to env.sh (which is not committed), adjust, and run:  source env.sh
# These are the variables the code reads. No credentials belong in this file.

# Where the model is served (vLLM, OpenAI-compatible API) and which model.
export AGENT_BASE_URL=http://127.0.0.1:8010/v1
export AGENT_MODEL=Qwen/Qwen3-4B

# Seconds the agent waits for one model reply. The reported runs used 300.
# Without this variable the code uses 900.
export AGENT_TIMEOUT=300

# Optional: where seoul.db is (default: next to the scripts) and where results go.
# export SEOUL_DB=/path/to/seoul.db
# export AGENT_RESULTS=/path/to/results

# Needed on the machine used for the reported runs (see start_vllm.sh):
# export VLLM_USE_FLASHINFER_SAMPLER=0
