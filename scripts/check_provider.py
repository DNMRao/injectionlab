"""One tiny LLM call, then ask OpenRouter which provider served it (must print Groq).

    uv run python scripts/check_provider.py

Uses the settings in .env. Costs a few hundred tokens.
"""

import time

import httpx

from injectionlab.config import get_settings
from injectionlab.llm import get_chat_model

s = get_settings()
reply = get_chat_model().invoke("Reply with the single word: ok")
print(f"endpoint {s.llm_base_url}  model {s.llm_model}  pinned to {s.llm_provider_only or '-'}")
gen_id = reply.response_metadata.get("id")  # OpenRouter's id (reply.id is LangChain's run id)
print(f"reply {reply.content!r}  generation id {gen_id}")
if "openrouter" not in s.llm_base_url:
    raise SystemExit("Not OpenRouter: the provider is simply the endpoint above.")
for _ in range(10):  # the stats need a moment to appear
    r = httpx.get("https://openrouter.ai/api/v1/generation", params={"id": gen_id},
                  headers={"Authorization": f"Bearer {s.llm_api_key}"}, timeout=20)
    if r.status_code == 200:
        d = r.json()["data"]
        print(f"served by: {d.get('provider_name')}   tokens {d.get('tokens_prompt')}"
              f"+{d.get('tokens_completion')}   cost ${d.get('total_cost')}")
        break
    time.sleep(2)
else:
    print(f"could not read the generation stats ({r.status_code}); check openrouter.ai Activity")
