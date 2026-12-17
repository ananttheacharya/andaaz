# Model and platform selection: best on AWS for Andaaz

We need to take a shaky, odd-angle, code-mixed cooking video and get *everything* out of it, with the highest accuracy possible. Capture runs offline, so we trade latency for accuracy. Live mode has the opposite constraint: it needs about 1–2 s responses.

## Video analysis

| Role | Pick | Why this one | Key facts (verified Dec 17 2026) |
|---|---|---|---|
| **Primary video witness** | **TwelveLabs Pegasus 1.5** (Bedrock) | Purpose-built video-language model.<br>`analysis_mode: time_based_metadata` returns **timestamped segments for definitions we write** (`ingredient_add`, `technique`…).<br>`general` mode supports JSON Schema.<br>`start_time`/`end_time` gives a native **"look closer"** tool.<br>`prompt_v2` attaches reference images. | `us.`/`global.twelvelabs.pegasus-1-5-v1:0`; cross-region only.<br>≤2 h / <2 GB via S3; the bucket must be in the calling region.<br>`maxOutputTokens` 512–98,304.<br>`inputPrompt` must be **omitted** in segment mode.<br>Structured output comes back as a JSON *string* in `message`.<br>Audio/speech use is **not documented**; spike s1 confirms. |
| **Second video witness, and live fast tier** | **Amazon Nova 2 Lite** (Bedrock) | Native **video**, image and text input. Fast and cheap. A different model family gives independent errors. | `us.`/`global.amazon.nova-2-lite-v1:0`.<br>Client tool calling is supported.<br>**No structured-output mode**, so we force a single `emit` tool. |
| **Moment search and live step localisation** | **TwelveLabs Marengo Embed 3.0** (Bedrock) | One 512-d space for visual, audio and transcription.<br>`find_moments("adds sugar")` points the orchestrator at the right clip; live mode matches the learner's frames to mom's step clips. | Async for video (≤4 h / 6 GB); sync for text and image.<br>Segmentation is `dynamic` (shot-based) or `fixed` (1–10 s).<br>36 languages. |
| **Reasoning brain** | **OpenAI GPT-6.3 Astra** (Bedrock) | Strongest reasoning; 1.05M context. Used as the orchestrator, critic, deep frame inspector and live judge. | `us.openai.gpt-6.3-astra`.<br>**Text and image only on Bedrock**, so it reasons over witness outputs and high-res stills, not raw video.<br>$8 / $40 per 1M tokens; the whole request pays 2× above 272K input, so we guard at 200K.<br>Strict JSON Schema via Converse `outputConfig`. |
| **AWS-native structural pass** (P1) | **Bedrock Data Automation**, video | Chapters, scene summaries, **text in video** (packet labels like "Amul Ghee", "Tata Salt"), open-set object boxes, custom blueprints. | About $0.05 per minute of video. |
| **Measurement** | **SageMaker AI** custom container: **SAM 3** + **Depth Anything 3** (+ YAMNet) | Language models can't measure volume. Text-prompted segmentation and tracking plus multi-view depth and poses from the shaky video give metric container size and **fill ml**. Camera shake gives parallax, which actually helps. | GPU async endpoint (g6/g5). CPU fallback is fine offline. |

## Transcription

| Rank | Pick | Strengths | Facts |
|---|---|---|---|
| 1 | **Sarvam Saaras v3** (SageMaker via AWS Marketplace) | Indic specialist: 22 Indian languages + English.<br>**`codemix` mode** for Hinglish and Kanglish.<br>Word timestamps. | Real-time ≤30 s per request, so we chunk at VAD pauses.<br>No batch transform and no diarization on SageMaker.<br>About $4/hr software on `ml.g6e.*`. |
| 2 | **Deepgram Nova-3 Multilingual** (SageMaker via AWS Marketplace) | hi, kn, mr, ta and te.<br>Word timestamps + confidence; diarization included in batch.<br>**Keyterm prompting**: we feed it our ingredient lexicon (jeera, hing, khoya, elaichi…). | `ml.g6.2xlarge` + $0.31 per audio hour.<br>`InvokeEndpoint` ≤25 MB, so we chunk. |
| 3 | **Amazon Transcribe** (managed) | Always on, no GPU or quota needed.<br>Word timestamps + confidence; diarization.<br>hi-IN: multi-language ID, custom vocabulary, CLM.<br>kn-IN / mr-IN: single language + custom vocabulary. | Batch for capture, streaming for live, and the fallback for everything. |
| (opt) | Whisper large-v3 / v3-turbo (JumpStart) | Open baseline | `huggingface-asr-whisper-large-v3[-turbo]` |

The **per-language winner is chosen by our own bake-off** (spike s5 plus the Saaras and Deepgram runs) on mom's audio, scored by WER and CER. Public Indic benchmarks contradict each other.

## Decision layer

| Role | Pick | Why this one | Key facts (checked Dec 17 2026, community sources) |
|---|---|---|---|
| **Classifier between models**, plus live triage and gates | **Jev** (TypeSafe AI) | Not a generator. It answers typed questions (`choice`, `score`, `noul`) with **calibrated confidence**, several in parallel, in about 70–500 ms. That's cheaper and faster than using Astra or Nova as a router, and the confidence gives us a principled "escalate when unsure" rule. | Not in the Bedrock catalog. It's an HTTPS API with a Bearer key, **text input only**. Priced per input token, with free output; no published rate limits. A community benchmark reports 94.9% routing accuracy for Jev vs 93.8% for a Haiku classifier (one README, not independent). **Fallback: Nova 2 Lite forced-tool classifier.** See PLAN.md decision points J1–J7. |

## Considered and rejected
- **Mistral Voxtral on Bedrock:** marked legacy, and audio input is reportedly refused.
- **Nova 2 Sonic as an ASR:** it's speech-to-speech, not a transcription service. It stays a P2 option for live voice.
- **Nova 2 Omni:** native audio and video, but a gated preview.
- **Wispr Flow:** not on AWS, and its API is enterprise-gated.
- **Rekognition Video:** generic labels; BDA and Pegasus cover more.

## Sources
- [Pegasus 1.5 request parameters](https://docs.aws.amazon.com/bedrock/latest/userguide/model-parameters-pegasus-1-5.md)
- [Pegasus 1.5 on Bedrock (AWS blog)](https://aws.amazon.com/blogs/machine-learning/pegasus-1-5-from-twelvelabs-is-now-available-in-amazon-bedrock/)
- [Marengo 3.0 request parameters](https://docs.aws.amazon.com/bedrock/latest/userguide/model-parameters-marengo-3.md)
- [Nova 2 Lite model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-2-lite.html)
- [GPT-6.3 Astra model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-6-3-astra.html)
- [BDA video blueprints](https://docs.aws.amazon.com/bedrock/latest/userguide/creating-blueprint-video.html)
- [Sarvam Saaras on SageMaker](https://docs.sarvam.ai/api/self-hosted/sagemaker/deploy-saaras)
- [Deepgram on SageMaker](https://developers.deepgram.com/docs/amazon-sagemaker)
- [Deepgram languages](https://developers.deepgram.com/docs/models-languages-overview)
- [Transcribe languages](https://docs.aws.amazon.com/transcribe/latest/dg/supported-languages.html)
- [Transcribe batch language ID](https://docs.aws.amazon.com/transcribe/latest/dg/lang-id-batch.html)
- [JumpStart models](https://docs.aws.amazon.com/sagemaker/latest/dg/jumpstart-foundation-models-latest.html)
- [AgentCore regions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agentcore-regions.html)
- [Jev as an LLM router (AWS Builder)](https://builder.aws.com/content/3JoJL1whRdHoUerKMxjg23g2rNe/jev-as-an-llm-router-fast-typed-decisions-for-model-selection)
- [Jev on AWS: decision layers (AWS Builder)](https://builder.aws.com/content/3K0rpiZCCJzqYrmxpWFuJtGotsx/jev-on-aws-building-fast-ai-decision-layers-with-aws)
- [jev-bedrock action group (GitHub)](https://github.com/codaaiteam/jev-bedrock)
- [Jev router benchmark (GitHub)](https://github.com/mkiem/int-model-router-gen-classifier)
- [AgentCore WebSocket](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-get-started-websocket.md)
