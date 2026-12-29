# syntax=docker/dockerfile:1
# The small language model that suggests statement heads (backend/app/financials/head_model.py).
# It has no login: keep it on the private network, reachable only by the backend.
FROM ghcr.io/ggml-org/llama.cpp:server-v1.2.0@sha256:e3f7294ef852457f7eaebcd34bf021e26a5d3433d5f8f01183787debd3e109ca

# Qwen3.5-2B, 4-bit (Apache 2.0). Baked in, so a start needs no download and the model never changes by itself.
# It goes in a folder that exists: ADD gives a folder it creates the file's mode, which other users cannot enter.
ADD --checksum=sha256:aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223 --chmod=644 \
    https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/resolve/f6d5376be1edb4d416d56da11e5397a961aca8ae/Qwen3.5-2B-Q4_K_M.gguf /app/heads.gguf

USER 10001
EXPOSE 8080

# Set to the CPUs the container may really use: the default counts the host's, and too many threads is far slower.
ENV LLAMA_ARG_THREADS=4

# Two slots, one per order of the heads (id_slot in head_model.py). "::" also serves IPv4. Takes about 3 GB of memory
# while working; after 10 idle minutes it unloads the model, and the next request loads it again.
ENTRYPOINT ["/app/llama-server", "--model", "/app/heads.gguf", "--host", "::", "--port", "8080", "--parallel", "2", "--ctx-size", "4096", "--cache-ram", "0", "--no-ui", "--sleep-idle-seconds", "600"]
