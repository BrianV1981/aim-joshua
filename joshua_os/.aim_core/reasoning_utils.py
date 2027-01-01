#!/usr/bin/env python3
import os
import json
import sys
import subprocess
import requests
import keyring

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from config_utils import CONFIG_PATH, OS_ROOT, PROJECT_ROOT, find_os_root, get_agy_roots


def find_aim_root():
    return find_os_root()


AIM_ROOT = OS_ROOT


def load_config():
    if not os.path.exists(CONFIG_PATH):
        return {}
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

GEMINI_REST_MODEL_ALIASES = {
    "agy-flash-latest": "gemini-2.5-flash",
    "agy-3-flash-preview": "gemini-2.5-flash",
    "agy-2.5-flash": "gemini-2.5-flash",
    "agy-2.5-flash-lite": "gemini-2.5-flash-lite",
    "agy-3.1-flash-lite-preview": "gemini-2.5-flash-lite",
    "agy-2.5-pro": "gemini-2.5-pro",
    "agy-3.1-pro-preview": "gemini-2.5-pro",
    "default": "gemini-2.5-flash",
    "": "gemini-2.5-flash",
}

_ERROR_PREFIXES = (
    "Error:",
    "[ERROR:",
    "Google API Error:",
    "Antigravity CLI Error",
    "Native CLI Exception:",
    "OpenRouter Error",
    "OpenRouter API Exception:",
    "Anthropic Error",
    "Anthropic API Exception:",
    "Ollama Error",
    "Codex CLI Error:",
    "Codex Error:",
    "OpenAI Error:",
)


def resolve_gemini_rest_model(model: str | None) -> str:
    """Map Antigravity CLI aliases (`agy-*`) to valid Gemini Generative Language REST model IDs."""
    cleaned = (model or "").strip()
    if cleaned in GEMINI_REST_MODEL_ALIASES:
        return GEMINI_REST_MODEL_ALIASES[cleaned]
    if cleaned.startswith("agy-"):
        return "gemini-" + cleaned[4:]
    return cleaned


def _scrub_credential_error(err: object, secret: str | None = None) -> str:
    msg = str(err)
    if secret:
        msg = msg.replace(secret, "[REDACTED_API_KEY]")
    try:
        from blackbox_vault import redact_secrets

        msg = redact_secrets(msg)
    except Exception:
        pass
    return msg


def is_reasoning_error(response: str | None) -> bool:
    """Return True if `generate_reasoning()` returned none/empty or a provider error sentinel."""
    if response is None:
        return True
    text = str(response).strip()
    if not text:
        return True
    return any(text.startswith(prefix) for prefix in _ERROR_PREFIXES)


def generate_reasoning(prompt, system_instruction="You are a helpful assistant.", brain_type="default_reasoning", config=None, timeout=45):
    """
    Unified entry point for AI reasoning tasks.
    Supports Tier-specific routing (Tier 1: Session Summarizer, Tier 2: Memory Proposer, etc.).
    """
    if config is None:
        config = load_config()

    # 1. Resolve Model Configuration (honor explicit tier or top-level model without hardcoded override)
    models_root = config.get("models", {}) if isinstance(config, dict) else {}
    tiers_root = models_root.get("tiers", {}) if isinstance(models_root.get("tiers"), dict) else {}
    model_config = tiers_root.get(brain_type) or models_root.get(brain_type)
    if not isinstance(model_config, dict) or not model_config:
        model_config = (
            tiers_root.get("default_reasoning")
            or models_root.get("default_reasoning")
            or {
                "provider": "google",
                "model": "gemini-2.5-flash",
                "endpoint": "https://generativelanguage.googleapis.com",
                "auth_type": "API Key",
            }
        )

    raw_provider = (model_config.get("provider") or "").strip().lower()
    provider = "local" if raw_provider in ("local", "ollama", "local (ollama)") else raw_provider
    model = (model_config.get("model") or "").strip()
    endpoint = model_config.get("endpoint")
    auth_type = model_config.get("auth_type", "API Key")

    # 2. Provider-Specific Execution
    if provider == "google":
        return execute_google(prompt, system_instruction, model, auth_type, timeout, brain_type=brain_type)
    elif provider == "local":
        num_ctx = config.get("settings", {}).get("ollama_num_ctx", 32768)
        return execute_ollama(prompt, system_instruction, model or "gemma4:e4b", endpoint, num_ctx)
    elif provider == "codex-cli":
        return execute_codex(prompt, system_instruction, model)
    elif provider == "openai-compat":
        return execute_openai(prompt, system_instruction, model, endpoint)
    elif provider == "openrouter":
        return execute_openrouter(prompt, system_instruction, model)
    elif provider == "anthropic":
        return execute_anthropic(prompt, system_instruction, model)

    return "Error: Unsupported Provider Configuration."

def cleanup_ephemeral_agy_sessions(project_ids=("ephemeral-internal", "ephemeral-pipeline", "ephemeral-batch")):
    """Purges headless ephemeral AGY sessions from conversation_summaries.db, conversations/, and brain/ across AGY 2.0 and legacy CLI."""
    import shutil
    import sqlite3

    purged = 0
    for agy_dir in get_agy_roots():
        summary_db = os.path.join(agy_dir, "conversation_summaries.db")
        if not os.path.isfile(summary_db):
            continue
        try:
            conn = sqlite3.connect(summary_db, timeout=10)
            placeholders = ",".join("?" for _ in project_ids)
            rows = conn.execute(
                f"SELECT conversation_id FROM conversation_summaries WHERE project_id IN ({placeholders})",
                tuple(project_ids),
            ).fetchall()
            cids = [r[0] for r in rows if r and r[0]]
            if cids:
                conn.executemany(
                    "DELETE FROM conversation_summaries WHERE conversation_id = ?",
                    [(cid,) for cid in cids],
                )
                conn.commit()
            conn.close()
            for cid in cids:
                db_file = os.path.join(agy_dir, "conversations", f"{cid}.db")
                if os.path.isfile(db_file):
                    try:
                        os.remove(db_file)
                    except OSError:
                        pass
                brain_path = os.path.join(agy_dir, "brain", cid)
                if os.path.isdir(brain_path):
                    shutil.rmtree(brain_path, ignore_errors=True)
                purged += 1
        except Exception:
            pass
    return purged


def execute_google(prompt, system_instruction, model, auth_type="API Key", timeout=45, brain_type="default_reasoning"):
    """Executes reasoning via the Antigravity API (Cloud) or Native CLI bridge."""

    if "OAuth" in auth_type:
        # Route 1: Native Antigravity CLI Bridge (Bypasses all REST API constraints)
        full_prompt = f"{system_instruction}\n\nCONTEXT:\n{prompt}"
        
        # PHASE 32 PROTECTION: Use separate tmp and config dirs for background tasks
        # to avoid recursion loops and session pollution.
        env = os.environ.copy()
        
        # because this is an internal API wrapper, not a primary user session.
        env["GEMINI_CLI_DISABLE_CHECKPOINT"] = "true"
        env["AIM_INTERNAL_REASONING"] = "1"

        # Increase timeout for Pro models
        effective_timeout = 120 if "pro" in model else timeout

        cmd = ["agy", "-p", "-", "-o", "json", "-y", "--dangerously-skip-permissions", "--project", "ephemeral-internal"]
        if model and model != "default":
            cmd.extend(["-m", model])

        try:
            import json

            safe_cwd = next(
                (
                    p
                    for p in (
                        os.path.join(PROJECT_ROOT, "memory-wiki"),
                        PROJECT_ROOT,
                        AIM_ROOT,
                        os.getcwd(),
                    )
                    if p and os.path.isdir(p)
                ),
                None,
            )
            res = subprocess.run(
                cmd,
                input=full_prompt,
                capture_output=True,
                text=True,
                timeout=effective_timeout,
                env=env,
                cwd=safe_cwd,
            )
            
            # PHASE 32: Capacity Lockout Interceptor
            if "MODEL_CAPACITY_EXHAUSTED" in res.stderr or "MODEL_CAPACITY_EXHAUSTED" in res.stdout:
                return "[ERROR: CAPACITY_LOCKOUT]"
                
            # ALWAYS attempt to extract JSON first, because retries can result in a non-zero exit code
            # even if the final retry successfully printed the JSON payload to stdout.
            json_objects = []
            stack = []
            start_idx = -1
            
            for i, char in enumerate(res.stdout):
                if char == '{':
                    if not stack:
                        start_idx = i
                    stack.append(char)
                elif char == '}':
                    if stack:
                        stack.pop()
                        if not stack:
                            json_objects.append(res.stdout[start_idx:i+1])
                            
            # Scan backwards from the last found JSON object
            for obj_str in reversed(json_objects):
                try:
                    parsed = json.loads(obj_str)
                    if isinstance(parsed, dict) and "response" in parsed:
                        return parsed["response"]
                except json.JSONDecodeError:
                    continue

            # If no JSON was found, THEN check if it crashed
            if res.returncode != 0:
                stderr_lines = res.stderr.strip().split('\n')
                real_error = "\n".join(stderr_lines[-10:]) # Grab the last 10 lines
                return f"Antigravity CLI Error (Code {res.returncode}): ... {real_error}"
                        
            return f"Error: No valid JSON payload found in CLI output. STDERR: {res.stderr.strip()[:100]}"
        except Exception as e:
            return f"Native CLI Exception: {e}"
        finally:
            cleanup_ephemeral_agy_sessions()
            
    # Route 2: Standard REST API (For pure API Key users — key in x-goog-api-key header, never URL, #197)
    api_key = keyring.get_password("aim-system", "google-api-key")
    if not api_key: return f"Error: No Antigravity API Key found in vault. Run {os.path.basename(AIM_ROOT)} tui to configure."

    rest_model = resolve_gemini_rest_model(model)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{rest_model}:generateContent"
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }

    payload = {
        "system_instruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"parts": [{"text": prompt}]}]
    }
    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=30)
        resp.raise_for_status()
        return resp.json()['candidates'][0]['content']['parts'][0]['text']
    except requests.exceptions.HTTPError as e:
        if e.response is not None and e.response.status_code == 429:
            return "[ERROR: CAPACITY_LOCKOUT]"
        return f"Google API Error: {_scrub_credential_error(e, api_key)}"
    except Exception as e:
        return f"Google API Error: {_scrub_credential_error(e, api_key)}"

def execute_openrouter(prompt, system_instruction, model):
    """Executes reasoning via OpenRouter."""
    api_key = keyring.get_password("aim-system", "openrouter-api-key")
    if not api_key: return "Error: OpenRouter API Key not found in vault."
    
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "HTTP-Referer": "https://github.com/kingb/aim",
        "X-Title": "A.I.M. Sovereign Intelligence",
        "Content-Type": "application/json"
    }
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": prompt}
        ]
    }
    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=60)
        if resp.status_code != 200:
            try:
                err_msg = resp.json().get('error', {}).get('message', resp.text)
                return f"OpenRouter Error ({resp.status_code}): {_scrub_credential_error(err_msg, api_key)}"
            except Exception:
                resp.raise_for_status()
        return resp.json()['choices'][0]['message']['content']
    except Exception as e:
        return f"OpenRouter API Exception: {_scrub_credential_error(e, api_key)}"

def execute_anthropic(prompt, system_instruction, model):
    """Executes reasoning via Anthropic API."""
    api_key = keyring.get_password("aim-system", "anthropic-api-key")
    if not api_key: return "Error: Anthropic API Key not found in vault."

    url = "https://api.anthropic.com/v1/messages"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json"
    }
    payload = {
        "model": model,
        "max_tokens": 4000,
        "system": system_instruction,
        "messages": [
            {"role": "user", "content": prompt}
        ]
    }
    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=60)
        if resp.status_code != 200:
            try:
                err_msg = resp.json().get('error', {}).get('message', resp.text)
                return f"Anthropic Error ({resp.status_code}): {_scrub_credential_error(err_msg, api_key)}"
            except Exception:
                resp.raise_for_status()
        return resp.json()['content'][0]['text']
    except Exception as e:
        return f"Anthropic API Exception: {_scrub_credential_error(e, api_key)}"

def execute_ollama(prompt, system_instruction, model, endpoint, num_ctx=32768):
    """Executes reasoning via Local Ollama."""
    url = endpoint or "http://127.0.0.1:11434/api/generate"
    payload = {
        "model": model,
        "prompt": f"{system_instruction}\n\nUSER: {prompt}",
        "stream": False,
        "options": {
            "num_ctx": num_ctx
        }
    }
    try:
        resp = requests.post(url, json=payload, timeout=60)
        if resp.status_code != 200:
            try:
                err_msg = resp.json().get('error', resp.text)
                return f"Ollama Error ({resp.status_code}): {err_msg}"
            except Exception:
                resp.raise_for_status()
        return resp.json().get('response', '')
    except Exception as e: return f"Ollama Error: {e}"

def execute_codex(prompt, system_instruction, model):
    """Executes reasoning via the Codex CLI (local bridge)."""
    try:
        # Pass system instruction + prompt to codex exec
        full_prompt = f"{system_instruction}\n\nCONTEXT:\n{prompt}"
        process = subprocess.run(
            ["codex", "exec", "-m", model, full_prompt],
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        output = process.stdout.strip()
        # Codex output often contains headers. We look for the marker 'codex'
        if "\ncodex\n" in output:
            return output.split("\ncodex\n")[-1].split("\ntokens used\n")[0].strip()
        return output
    except subprocess.CalledProcessError as e:
        err_out = e.stderr.strip() if e.stderr else (e.stdout.strip() if e.stdout else "")
        for line in err_out.split('\n'):
            if "ERROR:" in line:
                try:
                    import json
                    err_json = json.loads(line.split("ERROR:", 1)[1].strip())
                    if "error" in err_json and "message" in err_json["error"]:
                        return f"Codex CLI Error: {err_json['error']['message']}"
                except Exception as e:
                    import sys; print(f"[DEBUG] Codex JSON parse error: {e}", file=sys.stderr)
                return f"Codex CLI Error: {line.strip()}"
        return f"Codex CLI Error: {err_out[-200:] if len(err_out)>200 else err_out}"
    except Exception as e: return f"Codex Error: {e}"

def execute_openai(prompt, system_instruction, model, endpoint):
    """Executes reasoning via OpenAI-Compatible endpoint."""
    if not endpoint or not str(endpoint).strip():
        return "Error: OpenAI-Compatible endpoint URL is not configured."
    api_key = (
        keyring.get_password("aim-system", "openai-api-key")
        or keyring.get_password("aim-system", "reasoning-api-key")
        or ""
    )
    url = endpoint if "/chat/completions" in endpoint else f"{endpoint.rstrip('/')}/v1/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": prompt}
        ]
    }
    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=60)
        resp.raise_for_status()
        return resp.json()['choices'][0]['message']['content']
    except Exception as e:
        return f"OpenAI Error: {_scrub_credential_error(e, api_key)}"

if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(generate_reasoning(sys.argv[1]))
