# Data model (owner: D)

- **System of record:** Aurora PostgreSQL Serverless v2 (PG ≥ 16.3 so it can scale to 0 ACU), with the **Data API** enabled (HTTP access, no VPC plumbing) and the `vector` and `pg_trgm` extensions.
- **Media and canonical graph files:** stored in S3.
- **Schema:** [`db/migrations/0001_init.sql`](../db/migrations/0001_init.sql).
- **Seeds:** [`db/seeds/`](../db/seeds).

> Demo-day note: auto-pause adds about 15 s to wake up. Set the minimum ACU to 0.5 on Dec 19–20.

```mermaid
erDiagram
  users ||--o{ family_members : ""
  families ||--o{ family_members : ""
  users ||--o{ captures : records
  captures ||--o{ witness_outputs : produces
  captures ||--o| recipes : yields
  recipes ||--o{ recipe_versions : versions
  recipe_versions ||--o{ recipe_ingredients : ""
  recipe_versions ||--o{ steps : ""
  recipe_versions ||--o{ step_edges : DAG
  recipe_versions ||--o{ step_checks : "monitoring program"
  recipe_versions ||--o{ intermediates : ""
  recipe_versions ||--o{ open_questions : ""
  ingredients_catalog ||--o{ recipe_ingredients : canonical
  units ||--o{ recipe_ingredients : unit
  dishes_catalog ||--o{ recipes : dish
  utensils_catalog ||--o{ user_utensils : class
  users ||--o{ user_utensils : calibrated
  users ||--o{ cook_sessions : cooks
  recipes ||--o{ cook_sessions : ""
  cook_sessions ||--o{ session_events : ""
  cook_sessions ||--o{ interventions : ""
  assets }o--|| users : owner
```

## Groups

| Group | Tables | Notes |
|---|---|---|
| Identity and family | `users`, `families`, `family_members` | `users.cognito_sub` is the join key from the JWT. Roles: `elder` (records), `cook`, `learner`. |
| Catalogs (knowledge base) | `units`, `ingredients_catalog`, `utensils_catalog`, `techniques_catalog`, `dishes_catalog` | Seeded from YAML. Synonyms are JSONB `{lang: [terms]}` with a GIN index. `pg_trgm` handles fuzzy matching of transcribed words ("gajjar" → carrot). |
| Capture provenance | `captures`, `witness_outputs`, `assets`, `llm_calls` | `llm_calls` is the cost ledger, written by `andaaz_common.bedrock`. |
| Recipes | `recipes`, `recipe_versions` (canonical `graph` JSONB), exploded `recipe_ingredients`, `steps`, `step_edges`, `step_checks`, `intermediates`, `open_questions` | The graph JSONB is the source of truth. Exploded rows are rebuilt on every version, for query and analytics. |
| Live | `user_utensils`, `cook_sessions`, `session_events` (append-only), `interventions` | `interventions.user_feedback` feeds the eval. |
| Search (P2) | `recipe_embeddings` (`vector(1024)`, Titan Text V2, HNSW cosine index) | |

## Conventions
- **Keys:** UUID primary keys, except catalogs, which use readable slug IDs (`carrot`, `katori`, `bhuno`).
- **Enumerations:** `CHECK` constraints instead of PG enums, so migrations stay cheap.
- **Ownership:** every recipe row carries `(recipe_id, version)`, and `recipe_versions` owns them with `ON DELETE CASCADE`.
- **Migrations:** numbered SQL files, applied by `tools/cli.py db migrate` through `rds-data`. Each applied file is recorded in `schema_migrations`.
