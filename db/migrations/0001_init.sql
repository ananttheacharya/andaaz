-- Andaaz — initial schema (Aurora PostgreSQL >= 16.3, Serverless v2, Data API)
-- Apply with: uv run python tools/cli.py db migrate
-- Enumerations use CHECK constraints (cheaper to evolve than PG enums).

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     text PRIMARY KEY,
    applied_at  timestamptz NOT NULL DEFAULT now()
);

-- ───────────────────────────── identity & family ─────────────────────────────
CREATE TABLE users (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    cognito_sub   text UNIQUE NOT NULL,
    display_name  text NOT NULL,
    email         text,
    phone         text,
    languages     text[] NOT NULL DEFAULT '{en-IN}',
    speech_lang   text NOT NULL DEFAULT 'en-IN',
    prefs         jsonb NOT NULL DEFAULT '{}'::jsonb,   -- spice tolerance, diet, units preference
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE families (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL,
    created_by  uuid NOT NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE family_members (
    family_id  uuid NOT NULL REFERENCES families(id) ON DELETE CASCADE,
    user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role       text NOT NULL CHECK (role IN ('elder', 'cook', 'learner')),
    relation   text,                                     -- mom, nani, ajji, son, ...
    joined_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (family_id, user_id)
);

-- ───────────────────────────── catalogs (knowledge base) ─────────────────────
CREATE TABLE units (
    code        text PRIMARY KEY,                        -- katori, tsp, tbsp, chutki, mutthi, ml, g, piece, inch, seeti
    kind        text NOT NULL CHECK (kind IN ('volume', 'mass', 'count', 'length', 'event_count', 'time', 'vague')),
    ml_lo       numeric,
    ml_nominal  numeric,
    ml_hi       numeric,
    g_nominal   numeric,                                 -- for mass units
    synonyms    jsonb NOT NULL DEFAULT '{}'::jsonb,       -- {"hi": ["katori","कटोरी"], "kn": [...]}
    notes       text
);

CREATE TABLE ingredients_catalog (
    id                text PRIMARY KEY,                  -- slug: carrot, sugar, ghee
    canonical_name    text NOT NULL,
    category          text NOT NULL,                     -- spice, dairy, vegetable, grain, sweetener, fat, liquid, nut, herb
    density_g_per_ml  numeric,                           -- bulk density (approximate; for ml→g)
    sensitivity       text NOT NULL DEFAULT 'medium' CHECK (sensitivity IN ('high', 'medium', 'low')),
    default_unit      text REFERENCES units(code),
    synonyms          jsonb NOT NULL DEFAULT '{}'::jsonb,
    notes             text
);
CREATE INDEX ingredients_catalog_name_trgm ON ingredients_catalog USING gin (canonical_name gin_trgm_ops);
CREATE INDEX ingredients_catalog_synonyms ON ingredients_catalog USING gin (synonyms jsonb_path_ops);

CREATE TABLE utensils_catalog (
    id                   text PRIMARY KEY,               -- katori, kadhai, patila, tawa, pressure_cooker_3l
    name                 text NOT NULL,
    shape                text NOT NULL CHECK (shape IN ('frustum', 'spherical_cap', 'cylinder', 'flat', 'other')),
    nominal_capacity_ml  numeric,
    nominal_diameter_cm  numeric,
    nominal_depth_cm     numeric,
    base_ratio           numeric,                        -- r_base / r_rim for frustums
    synonyms             jsonb NOT NULL DEFAULT '{}'::jsonb,
    notes                text
);

CREATE TABLE techniques_catalog (
    id           text PRIMARY KEY,                       -- bhunna, tadka, ubaalna, kadhna
    name         text NOT NULL,
    description  text NOT NULL,
    visual_cues  text[] NOT NULL DEFAULT '{}',
    audio_cues   text[] NOT NULL DEFAULT '{}',
    synonyms     jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE dishes_catalog (
    id              text PRIMARY KEY,                    -- gajar_ka_halwa, masala_chai, ellu_bella
    name            text NOT NULL,
    region          text,
    festival_tags   text[] NOT NULL DEFAULT '{}',        -- lohri, makar_sankranti, pongal, christmas, winter
    typical_ratios  jsonb NOT NULL DEFAULT '{}'::jsonb,   -- priors for quantity resolution, per 1 kg main ingredient
    synonyms        jsonb NOT NULL DEFAULT '{}'::jsonb,
    notes           text
);

-- ───────────────────────────── media & capture provenance ────────────────────
CREATE TABLE assets (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id      uuid REFERENCES users(id),
    kind          text NOT NULL CHECK (kind IN ('video', 'audio', 'frame', 'crop', 'clip', 'depth', 'json', 'yaml', 'other')),
    s3_uri        text NOT NULL,
    sha256        text,
    mime          text,
    t_sec         numeric,                               -- position within the source video, if any
    width         integer,
    height        integer,
    duration_sec  numeric,
    meta          jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX assets_sha256 ON assets (sha256);

CREATE TABLE captures (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    author_id          uuid NOT NULL REFERENCES users(id),
    family_id          uuid REFERENCES families(id),
    status             text NOT NULL DEFAULT 'uploaded'
                       CHECK (status IN ('uploaded', 'processing', 'needs_answers', 'completed', 'failed')),
    source_type        text NOT NULL DEFAULT 'recording' CHECK (source_type IN ('recording', 'youtube', 'web')),
    source_uri         text,
    dish_hint          text,
    languages          text[] NOT NULL DEFAULT '{}',
    servings_hint      numeric,
    raw_asset_ids      uuid[] NOT NULL DEFAULT '{}',
    video_sha256       text,
    sfn_execution_arn  text,
    progress           jsonb NOT NULL DEFAULT '{}'::jsonb,  -- {"w1_pegasus_segments": "done", ...}
    cost_usd           numeric(10, 4) NOT NULL DEFAULT 0,
    error              text,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE witness_outputs (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    capture_id       uuid NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
    witness          text NOT NULL,                      -- w1_pegasus_segments, w4_saaras, ...
    witness_version  text NOT NULL DEFAULT '1',
    model_id         text,
    status           text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'done', 'failed', 'skipped')),
    s3_uri           text,
    metrics          jsonb NOT NULL DEFAULT '{}'::jsonb,
    cost_usd         numeric(10, 4) NOT NULL DEFAULT 0,
    created_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (capture_id, witness, witness_version)
);

-- Cost/latency ledger: one row per model/service call (written by andaaz_common.bedrock)
CREATE TABLE llm_calls (
    id             bigserial PRIMARY KEY,
    capture_id     uuid REFERENCES captures(id) ON DELETE SET NULL,
    session_id     uuid,
    purpose        text NOT NULL,                        -- w1_pegasus_segments, orchestrator, live.nova_check, ...
    model_id       text NOT NULL,
    input_tokens   integer,
    output_tokens  integer,
    media_seconds  numeric,
    cost_usd       numeric(10, 5),
    latency_ms     integer,
    ok             boolean NOT NULL DEFAULT true,
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX llm_calls_capture ON llm_calls (capture_id);
CREATE INDEX llm_calls_session ON llm_calls (session_id);

-- ───────────────────────────── recipes ───────────────────────────────────────
CREATE TABLE recipes (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    author_id        uuid NOT NULL REFERENCES users(id),
    family_id        uuid REFERENCES families(id),
    capture_id       uuid REFERENCES captures(id),
    dish_id          text REFERENCES dishes_catalog(id),
    title            text NOT NULL,
    title_native     text,
    current_version  integer NOT NULL DEFAULT 1,
    status           text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'needs_answers', 'verified_by_author', 'archived')),
    visibility       text NOT NULL DEFAULT 'family' CHECK (visibility IN ('private', 'family', 'public')),
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX recipes_family ON recipes (family_id);
CREATE INDEX recipes_title_trgm ON recipes USING gin (title gin_trgm_ops);

CREATE TABLE recipe_versions (
    recipe_id       uuid NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    version         integer NOT NULL,
    graph           jsonb NOT NULL,                      -- canonical Recipe Graph (schemas/recipe_graph.schema.json)
    schema_version  text NOT NULL DEFAULT '1.0',
    yaml_s3_uri     text,
    confidence      numeric,
    created_by      text NOT NULL CHECK (created_by IN ('orchestrator', 'verifier', 'clarify', 'author', 'import')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (recipe_id, version)
);

CREATE TABLE recipe_ingredients (
    recipe_id   uuid NOT NULL,
    version     integer NOT NULL,
    ing_key     text NOT NULL,                           -- id inside the graph
    catalog_id  text REFERENCES ingredients_catalog(id),
    name        text NOT NULL,
    name_native text,
    said_as     text,
    qty_value   numeric,
    qty_unit    text REFERENCES units(code),
    qty_ml      numeric,
    qty_g       numeric,
    qty_count   numeric,
    range_lo    numeric,
    range_hi    numeric,
    range_unit  text CHECK (range_unit IN ('ml', 'g', 'count', 'unit')),
    to_taste    boolean NOT NULL DEFAULT false,
    confidence  numeric,
    method      text CHECK (method IN ('speech', 'geometry', 'vision', 'prior', 'author', 'import')),
    prep        jsonb NOT NULL DEFAULT '{}'::jsonb,
    evidence    jsonb NOT NULL DEFAULT '[]'::jsonb,
    PRIMARY KEY (recipe_id, version, ing_key),
    FOREIGN KEY (recipe_id, version) REFERENCES recipe_versions(recipe_id, version) ON DELETE CASCADE
);
CREATE INDEX recipe_ingredients_catalog ON recipe_ingredients (catalog_id);

CREATE TABLE steps (
    recipe_id            uuid NOT NULL,
    version              integer NOT NULL,
    step_key             text NOT NULL,
    idx                  integer NOT NULL,
    kind                 text NOT NULL CHECK (kind IN ('prep', 'cook', 'rest', 'assemble', 'serve')),
    title                text,
    instruction          text NOT NULL,
    instruction_native   text,
    mom_quote            text,
    mom_clip_asset       text,
    t_start              numeric,
    t_end                numeric,
    duration_expected_s  numeric,
    duration_lo_s        numeric,
    duration_hi_s        numeric,
    heat                 text CHECK (heat IN ('off', 'low', 'medium', 'high', 'variable')),
    techniques           text[] NOT NULL DEFAULT '{}',
    done_when            jsonb NOT NULL DEFAULT '{}'::jsonb,
    reference            jsonb NOT NULL DEFAULT '{}'::jsonb,
    tips                 text[] NOT NULL DEFAULT '{}',
    warnings             text[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (recipe_id, version, step_key),
    FOREIGN KEY (recipe_id, version) REFERENCES recipe_versions(recipe_id, version) ON DELETE CASCADE
);

CREATE TABLE step_edges (
    recipe_id  uuid NOT NULL,
    version    integer NOT NULL,
    from_step  text NOT NULL,
    to_step    text NOT NULL,
    kind       text NOT NULL CHECK (kind IN ('sequence', 'parallel_ok', 'waits_for')),
    PRIMARY KEY (recipe_id, version, from_step, to_step),
    FOREIGN KEY (recipe_id, version) REFERENCES recipe_versions(recipe_id, version) ON DELETE CASCADE
);

CREATE TABLE step_checks (
    recipe_id  uuid NOT NULL,
    version    integer NOT NULL,
    check_key  text NOT NULL,
    step_key   text NOT NULL,
    kind       text NOT NULL CHECK (kind IN ('portion', 'cut_size', 'doneness', 'order', 'timing', 'heat', 'safety')),
    target     jsonb NOT NULL DEFAULT '{}'::jsonb,
    tolerance  jsonb NOT NULL DEFAULT '{}'::jsonb,
    severity   text NOT NULL CHECK (severity IN ('info', 'nudge', 'warn', 'urgent')),
    source     text,
    PRIMARY KEY (recipe_id, version, check_key),
    FOREIGN KEY (recipe_id, version) REFERENCES recipe_versions(recipe_id, version) ON DELETE CASCADE
);

CREATE TABLE intermediates (
    recipe_id    uuid NOT NULL,
    version      integer NOT NULL,
    key          text NOT NULL,
    name         text NOT NULL,
    produced_by  text,
    PRIMARY KEY (recipe_id, version, key),
    FOREIGN KEY (recipe_id, version) REFERENCES recipe_versions(recipe_id, version) ON DELETE CASCADE
);

CREATE TABLE open_questions (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    recipe_id        uuid NOT NULL,
    version          integer NOT NULL,
    q_key            text NOT NULL,
    question         text NOT NULL,
    question_native  text,
    field_path       text,
    t_sec            numeric,
    asset_id         uuid REFERENCES assets(id),
    priority         smallint NOT NULL DEFAULT 3 CHECK (priority BETWEEN 1 AND 5),
    status           text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'answered', 'dismissed')),
    answer_text      text,
    answer_asset_id  uuid REFERENCES assets(id),
    answered_by      uuid REFERENCES users(id),
    answered_at      timestamptz,
    FOREIGN KEY (recipe_id, version) REFERENCES recipe_versions(recipe_id, version) ON DELETE CASCADE
);
CREATE INDEX open_questions_recipe ON open_questions (recipe_id, status);

CREATE TABLE recipe_embeddings (
    recipe_id   uuid PRIMARY KEY REFERENCES recipes(id) ON DELETE CASCADE,
    model_id    text NOT NULL,
    embedding   vector(1024) NOT NULL,                   -- Titan Text Embeddings V2
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX recipe_embeddings_hnsw ON recipe_embeddings USING hnsw (embedding vector_cosine_ops);

-- ───────────────────────────── live mode ─────────────────────────────────────
CREATE TABLE user_utensils (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id        uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    utensil_class  text NOT NULL REFERENCES utensils_catalog(id),
    label          text NOT NULL,                        -- "blue steel katori"
    capacity_ml    numeric NOT NULL,
    diameter_cm    numeric,
    depth_cm       numeric,
    shape          text CHECK (shape IN ('frustum', 'spherical_cap', 'cylinder', 'flat', 'other')),
    measurement    jsonb NOT NULL DEFAULT '{}'::jsonb,    -- {sigma_ml, method: "arcore_scan"|"water"|"manual", n_scans}
    photo_asset    uuid REFERENCES assets(id),
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX user_utensils_user ON user_utensils (user_id);

CREATE TABLE cook_sessions (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         uuid NOT NULL REFERENCES users(id),
    recipe_id       uuid NOT NULL REFERENCES recipes(id),
    version         integer NOT NULL,
    servings        numeric NOT NULL,
    lang            text NOT NULL,
    status          text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed', 'abandoned')),
    started_at      timestamptz NOT NULL DEFAULT now(),
    ended_at        timestamptz,
    outcome_rating  smallint CHECK (outcome_rating BETWEEN 1 AND 5),
    summary         jsonb NOT NULL DEFAULT '{}'::jsonb,
    cost_usd        numeric(10, 4) NOT NULL DEFAULT 0
);

CREATE TABLE session_events (
    id          bigserial PRIMARY KEY,
    session_id  uuid NOT NULL REFERENCES cook_sessions(id) ON DELETE CASCADE,
    t_ms        bigint NOT NULL,
    type        text NOT NULL,                           -- event kinds, step transitions, user commands, transcripts
    step_key    text,
    payload     jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX session_events_session_t ON session_events (session_id, t_ms);

CREATE TABLE interventions (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id     uuid NOT NULL REFERENCES cook_sessions(id) ON DELETE CASCADE,
    t_ms           bigint NOT NULL,
    step_key       text,
    check_key      text,
    kind           text,
    severity       text NOT NULL CHECK (severity IN ('info', 'nudge', 'warn', 'urgent')),
    tier           text NOT NULL CHECK (tier IN ('deterministic', 'nova', 'astra', 'agent')),
    confidence     numeric,
    text           text NOT NULL,
    text_native    text,
    latency_ms     integer,
    user_feedback  text CHECK (user_feedback IN ('helpful', 'wrong', 'ignored')),
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX interventions_session ON interventions (session_id, t_ms);

INSERT INTO schema_migrations (version) VALUES ('0001_init') ON CONFLICT DO NOTHING;
