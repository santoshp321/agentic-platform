# Customer Support Agent

Python project for the agent and policy RAG work. Phase 2.3 currently contains the local return-policy ingestion and retrieval foundation.

## Local setup

1. Install Ollama on Windows and pull the approved model from Windows PowerShell:

   ```powershell
   ollama pull nomic-embed-text:v1.5
   ```

2. In Windows user environment variables, set `OLLAMA_HOST` to `0.0.0.0:11434`. Quit Ollama from the taskbar and start it again so the setting takes effect. WSL2 NAT mode reaches Windows services through the Windows host IP. Binding to `0.0.0.0` exposes the listener on network interfaces, so keep the Windows firewall restricted to trusted/private access.
3. In WSL, set the Ollama client host to the Windows host address:

   ```sh
   export OLLAMA_HOST="http://$(ip route show default | awk '{print $3}'):11434"
   curl "$OLLAMA_HOST/api/tags"
   ```

   Keep ingestion/retrieval commands in this same WSL shell, because `export` applies to this shell and its child processes only. In a new terminal, repeat the export first. The Python application reads `OLLAMA_HOST`; if it is unset, the Ollama client SDK uses its standard local-server default.
4. From this directory, run `uv sync` to create the environment from the committed lockfile.
5. Build or refresh the local policy index:

   ```sh
   uv run python -m customer_support_agent ingest
   ```

6. Retrieve policy evidence for a question:

   ```sh
   uv run python -m customer_support_agent search "Does a damaged item get extra return days?"
   ```

The local Chroma database is created under `data/chroma/` and is not committed. Ingestion is explicit; starting a future service will not silently re-index the document. Retrieval checks the current DOCX hash and asks for re-ingestion if the policy changed.

## Tests

Run deterministic tests with:

```sh
uv run pytest
```

The optional real-Ollama retrieval tests run when the local Ollama API is reachable and the approved embedding model is installed. Otherwise, those tests are skipped; deterministic pipeline and policy-question tests still run.
