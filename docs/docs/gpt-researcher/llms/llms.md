# Configure LLM

As described in the [introduction](/docs/gpt-researcher/gptr/config), the default LLM and embedding is OpenAI due to its superior performance and speed. 
With that said, GPT Researcher supports various open/closed source LLMs and embeddings, and you can easily switch between them by updating the `SMART_LLM`, `FAST_LLM` and `EMBEDDING` env variables. You might also need to include the provider API key and corresponding configuration params.

Current supported LLMs are `openai`, `anthropic`, `azure_openai`, `cohere`, `google_vertexai`, `google_genai`, `fireworks`, `ollama`, `together`, `mistralai`, `huggingface`, `groq`, `bedrock`, `litellm`, `minimax`, `atlascloud` and `nebius`.

Current supported embeddings are `openai`, `azure_openai`, `cohere`, `google_vertexai`, `google_genai`, `fireworks`, `ollama`, `together`, `mistralai`, `huggingface`, `nomic` ,`voyageai`, `bedrock` and `nebius`.

To learn more about support customization options see [here](/docs/gpt-researcher/gptr/config).

**Please note**: GPT Researcher is optimized and heavily tested on GPT models. Some other models might run into context limit errors, and unexpected responses.
> **Token limits**: Modern long-output models (Claude 4.x, GPT-5)
> require raising `SMART_TOKEN_LIMIT` and related variables above
> their defaults to avoid truncated reports. See
> [config documentation](../gptr/config#recommended-values-for-modern-long-output-models)
> for recommended values.

Please provide any feedback in our [Discord community](https://discord.gg/QgZXvJAccX) channel, so we can better improve the experience and performance.

Below you can find examples for how to configure the various supported LLMs.

## OpenAI

```env
# set the custom OpenAI API key
OPENAI_API_KEY=[Your Key]

# specify llms
FAST_LLM=openai:gpt-5.4-mini
SMART_LLM=openai:gpt-5.4
STRATEGIC_LLM=openai:gpt-5.4

# specify embedding
EMBEDDING=openai:text-embedding-3-small
```


## Custom LLM

Create a local OpenAI API using [llama.cpp Server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md#quick-start).

For custom LLM, specify "openai:&#123;your-llm&#125;"
```env
# set the custom OpenAI API url
OPENAI_BASE_URL=http://localhost:1234/v1
# set the custom OpenAI API key
OPENAI_API_KEY=dummy_key

# specify custom llms  
FAST_LLM=openai:your_fast_llm
SMART_LLM=openai:your_smart_llm
STRATEGIC_LLM=openai:your_strategic_llm
```

The same pattern works with any hosted OpenAI-compatible endpoint. For example, [LLMTR](https://llmtr.com) is a gateway at `https://llmtr.com/v1`. Set `OPENAI_BASE_URL` to that URL, put your LLMTR API key in `OPENAI_API_KEY`, and use `openai:<model>` with a vendor/model id from the LLMTR catalog:

```env
OPENAI_BASE_URL=https://llmtr.com/v1
OPENAI_API_KEY=<your LLMTR API key>

FAST_LLM=openai:minimax/minimax-m3.1-flash
SMART_LLM=openai:minimax/minimax-m3.1-flash
STRATEGIC_LLM=openai:minimax/minimax-m3.1-flash
```

For custom embedding, set "custom:&#123;your-embedding&#125;"
```env
# set the custom OpenAI API url
OPENAI_BASE_URL=http://localhost:1234/v1
# set the custom OpenAI API key
OPENAI_API_KEY=dummy_key

# specify the custom embedding model   
EMBEDDING=custom:your_embedding
```


When chat and embeddings share `OPENAI_BASE_URL`, set both model IDs. For example, this `.env` uses [Infron](https://infron.ai/docs/overview/quickstart/embedding) for both:

```env
OPENAI_BASE_URL=https://llm.onerouter.pro/v1
OPENAI_API_KEY=replace-with-your-infron-key
FAST_LLM=openai:openai/gpt-4o-mini
SMART_LLM=openai:openai/gpt-4o-mini
STRATEGIC_LLM=openai:openai/gpt-4o-mini
VISION_LLM=openai:openai/gpt-4o-mini
EMBEDDING=custom:qwen/qwen3-embedding-0.6b
EMBEDDING_KWARGS='{"model_kwargs":{"encoding_format":"float"}}'
```

The part before `:` selects a GPT Researcher client. Keep the full model ID after it, including `openai/` or `qwen/`. The `custom` embedding client sends text instead of token IDs. If you change embedding models, rebuild your index before querying it.

## Azure OpenAI

In Azure OpenAI you have to chose which models you want to use and make deployments for each model. You do this on the [Azure OpenAI Portal](https://portal.azure.com/). 

In January 2025 the models that are recommended to use are: 

- gpt-4o-mini
- gpt-4o
- o1-preview or o1-mini (You might need to request access to these models before you can deploy them).

Please then specify the model names/deployment names in your `.env` file.

**Required Precondition** 

- Your endpoint can have any valid name.
- A model's deployment name *must be the same* as the model name.
- You need to deploy an *Embedding Model*: To ensure optimal performance, GPT Researcher requires the 'text-embedding-3-large' model. Please deploy this specific model to your Azure Endpoint.

**Recommended**:

- Quota increase: You should also request a quota increase especially for the embedding model, as the default quota is not sufficient. 

```env
# set the azure api key and deployment as you have configured it in Azure Portal. There is no default access point unless you configure it yourself!
AZURE_OPENAI_API_KEY=[Your Key]
AZURE_OPENAI_ENDPOINT=https://&#123;your-endpoint&#125;.openai.azure.com/
OPENAI_API_VERSION=2024-05-01-preview

# each string is "azure_openai:deployment_name". ensure that your deployment have the same name as the model you use!
FAST_LLM=azure_openai:gpt-4o-mini
SMART_LLM=azure_openai:gpt-4o
STRATEGIC_LLM=azure_openai:o1-preview

# specify embedding
EMBEDDING=azure_openai:text-embedding-3-large
```

Add `langchain-azure-dynamic-sessions` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it

## Ollama

GPT Researcher supports both Ollama LLMs and embeddings. You can choose each or both.
To use [Ollama](http://www.ollama.com) you can set the following environment variables

```env
OLLAMA_BASE_URL=http://localhost:11434
FAST_LLM=ollama:llama3
SMART_LLM=ollama:llama3
STRATEGIC_LLM=ollama:llama3

EMBEDDING=ollama:nomic-embed-text
```

Add `langchain-ollama` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it

### Granite with Ollama

GPT Researcher has custom prompt formatting for the [Granite family of models](https://ollama.com/search?q=granite). To use
the right formatting, you can set the following environment variables:

```env
OLLAMA_BASE_URL=http://localhost:11434
FAST_LLM=ollama:granite3.3:2b
SMART_LLM=ollama:granite3.3:8b
STRATEGIC_LLM=ollama:granite3.3:8b
PROMPT_FAMILY=granite
```

## Groq

GroqCloud provides advanced AI hardware and software solutions designed to deliver amazingly fast AI inference performance.
To leverage Groq in GPT-Researcher, you will need a GroqCloud account and an API Key. (__NOTE:__ Groq has a very _generous free tier_.)

### Sign up
- You can signup here: [https://console.groq.com/login](https://console.groq.com/login)
- Once you are logged in, you can get an API Key here: [https://console.groq.com/keys](https://console.groq.com/keys)

- Once you have an API key, you will need to add it to your `systems environment` using the variable name:
`GROQ_API_KEY=*********************`

### Update env vars
And finally, you will need to configure the GPT-Researcher Provider and Model variables:

```env
GROQ_API_KEY=[Your Key]

# Set one of the LLM models supported by Groq
FAST_LLM=groq:Mixtral-8x7b-32768
SMART_LLM=groq:Mixtral-8x7b-32768
STRATEGIC_LLM=groq:Mixtral-8x7b-32768
```

Add `langchain-groq` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it

__NOTE:__ As of the writing of this Doc (May 2024), the available Language Models from Groq are:

* Llama3-70b-8192
* Llama3-8b-8192
* Mixtral-8x7b-32768
* Gemma-7b-it


## Anthropic

Refer to Anthropic [Getting started page](https://docs.anthropic.com/en/api/getting-started) to obtain Anthropic API key. Update the corresponding env vars, for example:
```env
ANTHROPIC_API_KEY=[Your Key]
FAST_LLM=anthropic:claude-haiku-4-5-20251001
SMART_LLM=anthropic:claude-opus-4-7
STRATEGIC_LLM=anthropic:claude-opus-4-7
```

Add `langchain-anthropic` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it

Anthropic does not offer its own embedding model, therefore, you'll want to either default to the OpenAI embedding model, or find another.


## Mistral AI

Sign up for a [Mistral API key](https://console.mistral.ai/users/api-keys/). 
Then update the corresponding env vars, for example:
```env
MISTRAL_API_KEY=[Your Key]
FAST_LLM=mistralai:open-mistral-7b
SMART_LLM=mistralai:mistral-large-latest
STRATEGIC_LLM=mistralai:mistral-large-latest

EMBEDDING=mistralai:mistral-embed
```

Add `langchain-mistralai` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it

## Together AI
[Together AI](https://www.together.ai/) offers an API to query [50+ leading open-source models](https://docs.together.ai/docs/inference-models) in a couple lines of code.
Then update corresponding env vars, for example:
```env
TOGETHER_API_KEY=[Your Key]
FAST_LLM=together:meta-llama/Llama-3-8b-chat-hf
SMART_LLM=together:meta-llama/Llama-3-70b-chat-hf
STRATEGIC_LLM=together:meta-llama/Llama-3-70b-chat-hf

EMBEDDING=mistralai:nomic-ai/nomic-embed-text-v1.5
```

Add `langchain-together` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it

## NetMind
[NetMind](https://netmind.ai/) provide a variety of [model API](https://www.netmind.ai/modelsLibrary) services—including LLM, image, text, audio, and video—that add limitless possibilities for scaling your application.
```env
NETMIND_API_KEY=[Your Key]

FAST_LLM=netmind:deepseek-ai/DeepSeek-V3-0324
SMART_LLM=netmind:deepseek-ai/DeepSeek-R1-0528
STRATEGIC_LLM=netmind:deepseek-ai/DeepSeek-V3-0324

EMBEDDING=netmind:nvidia/NV-Embed-v2
```
Add langchain-netmind to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or pip install it

## HuggingFace

This integration requires a bit of extra work. Follow [this guide](https://python.langchain.com/v0.1/docs/integrations/chat/huggingface/) to learn more.
After you've followed the tutorial above, update the env vars:
```env
HUGGINGFACE_API_KEY=[Your Key]
FAST_LLM=huggingface:HuggingFaceH4/zephyr-7b-beta
SMART_LLM=huggingface:HuggingFaceH4/zephyr-7b-beta
STRATEGIC_LLM=huggingface:HuggingFaceH4/zephyr-7b-beta

EMBEDDING=huggingface:sentence-transformers/all-MiniLM-L6-v2
```

Add `langchain-huggingface` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it

## Google Gemini

Sign up [here](https://ai.google.dev/gemini-api/docs/api-key) for obtaining a Google Gemini API Key and update the following env vars:
```env
GOOGLE_API_KEY=[Your Key]
FAST_LLM=google_genai:gemini-3.5-flash-lite
SMART_LLM=google_genai:gemini-3.8-flash
STRATEGIC_LLM=google_genai:gemini-3.8-flash

EMBEDDING=google_genai:models/gemini-embedding-2
```

Add `langchain-google-genai` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it

## Google VertexAI

```env
FAST_LLM=google_vertexai:gemini-1.5-flash-001
SMART_LLM=google_vertexai:gemini-1.5-pro-001
STRATEGIC_LLM=google_vertexai:gemini-1.5-pro-001

EMBEDDING=google_vertexai:text-embedding-004
```

Add `langchain-google-vertexai` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it

## Cohere

```env
COHERE_API_KEY=[Your Key]
FAST_LLM=cohere:command
SMART_LLM=cohere:command-nightly
STRATEGIC_LLM=cohere:command-nightly

EMBEDDING=cohere:embed-english-v3.0
```

Add `langchain-cohere` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it

## Fireworks

```env
FIREWORKS_API_KEY=[Your Key]
base_url=https://api.fireworks.ai/inference/v1/completions
FAST_LLM=fireworks:accounts/fireworks/models/mixtral-8x7b-instruct
SMART_LLM=fireworks:accounts/fireworks/models/mixtral-8x7b-instruct
STRATEGIC_LLM=fireworks:accounts/fireworks/models/mixtral-8x7b-instruct

EMBEDDING=fireworks:nomic-ai/nomic-embed-text-v1.5
```

Add `langchain-fireworks` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it

## Bedrock

```env
FAST_LLM=bedrock:anthropic.claude-3-sonnet-20240229-v1:0
SMART_LLM=bedrock:anthropic.claude-3-sonnet-20240229-v1:0
STRATEGIC_LLM=bedrock:anthropic.claude-3-sonnet-20240229-v1:0

EMBEDDING=bedrock:amazon.titan-embed-text-v2:0
```

Add `langchain_aws` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it

## LiteLLM

```env
FAST_LLM=litellm:perplexity/pplx-7b-chat
SMART_LLM=litellm:perplexity/pplx-70b-chat
STRATEGIC_LLM=litellm:perplexity/pplx-70b-chat
```

Add `langchain_community` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it

## xAI

```env
FAST_LLM=xai:grok-beta
SMART_LLM=xai:grok-beta
STRATEGIC_LLM=xai:grok-beta
```

Add `langchain_xai` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it

## DeepSeek
```env
DEEPSEEK_API_KEY=[Your Key]
FAST_LLM=deepseek:deepseek-chat
SMART_LLM=deepseek:deepseek-chat
STRATEGIC_LLM=deepseek:deepseek-chat
```

## Dashscope

```envs
DASHSCOPE_API_KEY=[Your Key]
export FAST_LLM=dashscope:qwen3-32b
export SMART_LLM=dashscope:qwen-turbo-2025-04-28
export STRATEGIC_LLM=dashscope:qwen-plus-latest

export EMBEDDING=dashscope:text-embedding-v3
```

Add `dashscope` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it

## Openrouter.ai

```env
OPENROUTER_API_KEY=[Your openrouter.ai key]
OPENAI_BASE_URL=https://openrouter.ai/api/v1
FAST_LLM=openrouter:google/gemini-2.0-flash-lite-001
SMART_LLM=openrouter:google/gemini-2.0-flash-001
STRATEGIC_LLM=openrouter:google/gemini-2.5-pro-exp-03-25
OPENROUTER_LIMIT_RPS=1  # Ratelimit request per second
EMBEDDING=google_genai:models/gemini-embedding-2 # openrouter doesn't support embedding models, use google instead its free
GOOGLE_API_KEY=[Your *google gemini* key]
```
## Forge

[Forge](https://github.com/TensorBlock/forge) is an open-source LLM router that provides unified access to 40+ AI providers through a single API.

```env
FORGE_API_KEY=[Your Key]
FAST_LLM=forge:OpenAI/gpt-4o-mini
SMART_LLM=forge:OpenAI/gpt-4o
STRATEGIC_LLM=forge:OpenAI/gpt-4o
```

Model names use the `Provider/model-name` format (e.g., `OpenAI/gpt-4o`, `Anthropic/claude-sonnet-4-5`).

## AI/ML API
#### AI/ML API provides 300+ AI models including Deepseek, Gemini, ChatGPT. The models run at enterprise-grade rate limits and uptimes.
You can check provider docs [_here_](https://docs.aimlapi.com/?utm_source=gptr&utm_medium=github&utm_campaign=integration)

And models overview is [_here_](https://aimlapi.com/models/?utm_source=gptr&utm_medium=github&utm_campaign=integration)

```env
AIMLAPI_API_KEY=[Your aimlapi.com key]
AIMLAPI_BASE_URL="https://api.aimlapi.com/v1"
FAST_LLM="aimlapi:claude-3-5-sonnet-20241022"
SMART_LLM="aimlapi:openai/o4-mini-2025-04-16"
STRATEGIC_LLM="aimlapi:x-ai/grok-3-mini-beta"
EMBEDDING="aimlapi:text-embedding-3-small"
```

## MiniMax

MiniMax provides OpenAI-compatible and Anthropic-compatible endpoints for the supported models.

Set the API key and choose the regional endpoint:

```env
MINIMAX_API_KEY=[Your Key]
MINIMAX_REGION=global_en
FAST_LLM=minimax:MiniMax-M3.1-Flash
SMART_LLM=minimax:MiniMax-M3.1-Flash
STRATEGIC_LLM=minimax:MiniMax-M3.1-Flash
EMBEDDING=minimax:embo-01
```

MINIMAX_REGION supports these endpoint pairs:

- global_en: OpenAI https://api.minimax.io/v1 and Anthropic https://api.minimax.io/anthropic
- cn_zh: OpenAI https://api.minimaxi.com/v1 and Anthropic https://api.minimaxi.com/anthropic

To use the Anthropic-compatible endpoint, set the provider to minimax_anthropic:

```env
MINIMAX_REGION=global_en
FAST_LLM=minimax_anthropic:MiniMax-M3.1-Flash
SMART_LLM=minimax_anthropic:MiniMax-M3.1-Flash
STRATEGIC_LLM=minimax_anthropic:MiniMax-M3.1-Flash
```

Recommended models:
- `MiniMax-M3.1-Flash` (default): 1,000,000-token context, up to 524,288 output tokens, adaptive thinking only.
- `MiniMax-M4`: 1,000,000-token context, up to 262,144 output tokens, adaptive thinking only; text, image, and video input. Costs about five times as much as Flash.
- `MiniMax-M3`: 1,000,000-token context; text, image, and video input; adaptive or disabled thinking.

Explicit model IDs in saved configuration and custom requests are passed through unchanged. The MiniMax default applies only when constructing a MiniMax provider without a model; set the environment variables above to select it for research tasks. Embeddings continue to use `embo-01`.

Flash and M4 support `low`, `medium`, `high`, `xhigh`, and `max` effort (default `max`). Use `LLM_KWARGS='{"reasoning_effort":"high"}'` for `minimax`, or `LLM_KWARGS='{"output_config":{"effort":"high"}}'` for `minimax_anthropic`. Do not send disabled thinking, effort `none`, `service_tier`, or `reasoning_split=false` with either. M3 ignores effort and defaults to adaptive thinking on the OpenAI-compatible endpoint and disabled thinking on the Anthropic-compatible endpoint.

Thinking tokens count toward `FAST_TOKEN_LIMIT`, `SMART_TOKEN_LIMIT` and `STRATEGIC_TOKEN_LIMIT`, so raise these limits or lower the effort if reports come back empty or cut off. If the model calls tools, as in report chat with web search, use `minimax_anthropic`: it sends the model's earlier thinking back after each tool call, which MiniMax recommends. The `minimax` provider does not.

Standard pricing per million input/output/cache-read tokens is $0.15/$0.60/$0.015 for Flash and $0.80/$3.10/$0.05 for M4. M3 is $0.30/$1.20/$0.06 for input up to 512k and $0.60/$2.40/$0.12 above 512k; priority pricing is 1.5 times standard. See the [MiniMax model guide](https://platform.minimax.io/docs/guides/models-intro.md) and [pricing](https://platform.minimax.io/docs/pricing/overview) for current limits and rates.

## Avian

[Avian](https://avian.io) provides an OpenAI-compatible API with access to cost-effective frontier models including DeepSeek-V3.2, Kimi-K2.5, and GLM-5.

Sign up at [avian.io](https://avian.io) to get an API key, then set the following environment variables:

```env
AVIAN_API_KEY=[Your Key]
FAST_LLM=avian:deepseek/deepseek-v3.2
SMART_LLM=avian:moonshotai/kimi-k2.5
STRATEGIC_LLM=avian:z-ai/glm-5
```

Available models:
- `deepseek/deepseek-v3.2` — 164K context, $0.26/$0.38 per 1M tokens
- `moonshotai/kimi-k2.5` — 131K context, $0.45/$2.20 per 1M tokens
- `z-ai/glm-5` — 131K context, $0.30/$2.55 per 1M tokens

## Atlas Cloud

[Atlas Cloud](https://www.atlascloud.ai) provides an OpenAI-compatible API with access to 300+ models (including DeepSeek, Llama, Qwen, and more) at competitive prices.

Sign up at [atlascloud.ai](https://www.atlascloud.ai) to get an API key, then set the following environment variables:

```env
ATLASCLOUD_API_KEY=[Your Key]
FAST_LLM=atlascloud:deepseek-ai/DeepSeek-V3
SMART_LLM=atlascloud:deepseek-ai/DeepSeek-R1
STRATEGIC_LLM=atlascloud:deepseek-ai/DeepSeek-R1
```

## Nebius Token Factory

[Nebius Token Factory](https://tokenfactory.nebius.com) serves 60+ open models (DeepSeek, Qwen, Llama, Kimi, and more) through an OpenAI-compatible API, and also hosts text-embedding models — so GPTR can run both its LLM and its embedding stack on a single provider.

Sign up at [tokenfactory.nebius.com](https://tokenfactory.nebius.com) to get an API key, then set the following environment variables:

```env
NEBIUS_API_KEY=[Your Key]
FAST_LLM=nebius:meta-llama/Llama-3.3-70B-Instruct
SMART_LLM=nebius:Qwen/Qwen3-235B-A22B-Instruct-2507
STRATEGIC_LLM=nebius:openai/gpt-oss-120b

EMBEDDING=nebius:Qwen/Qwen3-Embedding-8B
```

Browse the full model catalog [_here_](https://tokenfactory.nebius.com/models). To point at a self-hosted or regional endpoint, set `NEBIUS_BASE_URL` (defaults to `https://api.tokenfactory.nebius.com/v1`).

## vLLM
```env
VLLM_OPENAI_API_KEY=[Your Key] # you can set this to 'EMPTY' or anything
VLLM_OPENAI_API_BASE=[Your base url] # for example http://localhost:8000/v1/
FAST_LLM=vllm_openai:Qwen/Qwen3-8B-AWQ
SMART_LLM=vllm_openai:Qwen/Qwen3-8B-AWQ
STRATEGIC_LLM=vllm_openai:Qwen/Qwen3-8B-AWQ
```

## Rapid-MLX

[Rapid-MLX](https://github.com/raullenchai/Rapid-MLX) is an OpenAI-compatible local server for Apple Silicon (macOS, M-series). GPT Researcher can use its chat and embedding models through the existing `openai` and `custom` providers.

Install Rapid-MLX and start a server with both models:

```bash
pip install rapid-mlx
rapid-mlx serve qwen3.5-4b-4bit --embedding-model embeddinggemma-2-4bit --port 8080
```

Set the following environment variables in GPT Researcher's `.env` file:

```env
OPENAI_BASE_URL=http://127.0.0.1:8080/v1
OPENAI_API_KEY=local
FAST_LLM=openai:qwen3.5-4b-4bit
SMART_LLM=openai:qwen3.5-4b-4bit
STRATEGIC_LLM=openai:qwen3.5-4b-4bit

EMBEDDING=custom:embeddinggemma-2-4bit
CONTEXT_FILTER=embeddings

# Web search without a search API key
RETRIEVER=duckduckgo
```

Rapid-MLX does not require an API key; `local` is a placeholder for the OpenAI client. `CONTEXT_FILTER=embeddings` enables local embedding-based context filtering instead of the default automatic filter. Web search and page scraping still require internet access.

The example pins port 8080 because GPT Researcher's web app uses 8000. Without `--port`, Rapid-MLX picks the first free port from 8000, so `OPENAI_BASE_URL` could point at the wrong port.

## Other Embedding Models

### Nomic

```env
EMBEDDING=nomic:nomic-embed-text-v1.5
```

### VoyageAI

```env
VOYAGE_API_KEY=[Your Key]
EMBEDDING=voyageai:voyage-law-2
```

Add `langchain-voyageai` to [requirements.txt](https://github.com/assafelovic/gpt-researcher/blob/master/requirements.txt) for Docker Support or `pip install` it
