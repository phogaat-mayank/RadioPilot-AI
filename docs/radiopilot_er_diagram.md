# RadioPilot AI — PostgreSQL Entity Relationship (ER) Diagram

> **Source:** Direct read-only schema inspection of PostgreSQL 16 (`database: radiopilot`, `schema: public`, container: `radiopilotai-postgres-1`, Alembic revision: `c832ac8ef9a1`).
> **Scope:** Includes all **19 tables**, **124 columns**, **10 foreign key constraints**, **unique constraints/indexes**, and **2 PostgreSQL enum types** present in the live database.

---

## Complete Mermaid ER Diagram

```mermaid
erDiagram
    users {
        int4 id PK "NOT NULL, auto-increment"
        varchar email UK "varchar(255), NOT NULL, unique index ix_users_email"
        varchar password_hash "varchar(255), NOT NULL"
        userrole role "ENUM(ADMIN, RJ, VIEWER, PRODUCER, GUEST), NOT NULL"
        bool is_active "NOT NULL"
        timestamptz created_at "NOT NULL"
    }

    songs {
        int4 id PK "NOT NULL, auto-increment"
        varchar title "varchar(255), NOT NULL, indexed ix_songs_title"
        varchar artist "varchar(255), NOT NULL"
        varchar album "varchar(255), NULL"
        varchar genre "varchar(100), NULL"
        float8 duration_seconds "NOT NULL"
        varchar file_path UK "varchar(1024), NOT NULL, unique songs_file_path_key"
        timestamptz created_at "NOT NULL"
    }

    playlists {
        int4 id PK "NOT NULL, auto-increment"
        varchar name UK "varchar(255), NOT NULL, unique playlists_name_key"
        text description "NULL"
        bool repeat_enabled "NOT NULL"
        bool shuffle_enabled "NOT NULL"
    }

    playlist_songs {
        int4 id PK "NOT NULL, auto-increment"
        int4 playlist_id FK,UK "NOT NULL, CASCADE, unique uq_playlist_song"
        int4 song_id FK,UK "NOT NULL, CASCADE, unique uq_playlist_song"
        int4 position "NOT NULL"
    }

    schedules {
        int4 id PK "NOT NULL, auto-increment"
        varchar name "varchar(255), NOT NULL"
        varchar event_type "varchar(50), NOT NULL"
        int4 playlist_id FK "NULL, NO ACTION"
        timestamptz run_at "NOT NULL, indexed ix_schedules_run_at"
        bool enabled "NOT NULL"
        json metadata_json "NOT NULL"
    }

    playback_history {
        int4 id PK "NOT NULL, auto-increment"
        int4 song_id FK "NULL, NO ACTION"
        varchar action "varchar(50), NOT NULL"
        float8 position_seconds "NOT NULL"
        varchar performed_by "varchar(255), NOT NULL"
        timestamptz occurred_at "NOT NULL"
    }

    listener_requests {
        int4 id PK "NOT NULL, auto-increment"
        int4 user_id FK "NOT NULL, CASCADE, indexed ix_listener_requests_user_id"
        varchar user_email "varchar(255), NOT NULL, indexed ix_listener_requests_user_email"
        varchar source "varchar(30), NOT NULL"
        text query_text "NOT NULL"
        varchar requested_song "varchar(255), NULL"
        text nova_reply "NULL"
        varchar status "varchar(30), NOT NULL, indexed ix_listener_requests_status"
        text admin_reply "NULL"
        int4 resolved_song_id FK "NULL, SET NULL"
        varchar resolved_song_title "varchar(255), NULL"
        varchar resolved_by "varchar(255), NULL"
        timestamptz created_at "NOT NULL"
        timestamptz resolved_at "NULL"
    }

    song_engagements {
        int4 id PK "NOT NULL, auto-increment"
        int4 user_id FK,UK "NOT NULL, CASCADE, unique uq_user_song_engagement"
        int4 song_id FK,UK "NOT NULL, CASCADE, unique uq_user_song_engagement"
        varchar kind UK "varchar(20), NOT NULL, unique uq_user_song_engagement"
        timestamptz created_at "NOT NULL"
    }

    ai_tasks {
        int4 id PK "NOT NULL, auto-increment"
        varchar task_type "varchar(80), NOT NULL, indexed ix_ai_tasks_task_type"
        varchar status "varchar(30), NOT NULL, indexed ix_ai_tasks_status"
        varchar agent_name "varchar(80), NOT NULL"
        varchar requested_by "varchar(255), NOT NULL"
        json input_json "NOT NULL"
        json output_json "NOT NULL"
        varchar model "varchar(120), NOT NULL"
        int4 execution_ms "NOT NULL"
        timestamptz created_at "NOT NULL"
        timestamptz completed_at "NULL"
    }

    ai_logs {
        int4 id PK "NOT NULL, auto-increment"
        int4 task_id FK "NULL, NO ACTION, indexed ix_ai_logs_task_id"
        varchar level "varchar(20), NOT NULL"
        text message "NOT NULL"
        varchar agent_name "varchar(80), NOT NULL"
        json metadata_json "NOT NULL"
        timestamptz created_at "NOT NULL"
    }

    ai_decisions {
        int4 id PK "NOT NULL, auto-increment"
        int4 task_id FK "NULL, NO ACTION, indexed ix_ai_decisions_task_id"
        varchar decision_type "varchar(80), NOT NULL"
        json decision_json "NOT NULL"
        varchar status "varchar(30), NOT NULL, indexed ix_ai_decisions_status"
        varchar approved_by "varchar(255), NULL"
        timestamptz created_at "NOT NULL"
    }

    ai_memory {
        int4 id PK "NOT NULL, auto-increment"
        varchar namespace UK "varchar(80), NOT NULL, unique uq_ai_memory_key"
        varchar memory_key UK "varchar(255), NOT NULL, unique uq_ai_memory_key"
        json value_json "NOT NULL"
        timestamptz updated_at "NOT NULL"
    }

    ai_conversations {
        int4 id PK "NOT NULL, auto-increment"
        varchar session_id "varchar(80), NOT NULL, indexed ix_ai_conversations_session_id"
        varchar role "varchar(20), NOT NULL"
        text content "NOT NULL"
        timestamptz created_at "NOT NULL"
    }

    ai_dj_settings {
        int4 id PK "NOT NULL, auto-increment"
        bool enabled "NOT NULL, default true"
        varchar voice_id "varchar(100), NOT NULL, default hi_IN-priyamvada-medium"
        varchar language "varchar(10), NOT NULL, default hi"
        int4 frequency "NOT NULL, default 1"
        int4 volume "NOT NULL, default 100"
        bool intro_enabled "NOT NULL, default true"
        bool outro_enabled "NOT NULL, default false"
        bool greeting_enabled "NOT NULL, default true"
        timestamptz updated_at "NOT NULL"
    }

    advertisements {
        int4 id PK "NOT NULL, auto-increment"
        varchar name "varchar(255), NOT NULL, indexed ix_advertisements_name"
        varchar file_path UK "varchar(1024), NOT NULL, unique advertisements_file_path_key"
        float8 duration_seconds "NOT NULL"
        bool active "NOT NULL"
        timestamptz created_at "NOT NULL"
    }

    system_state {
        int4 id PK "NOT NULL, auto-increment"
        stationmode mode "ENUM(AUTOPILOT, MANUAL), NOT NULL"
        int4 volume "NOT NULL"
        bool emergency_active "NOT NULL"
        timestamptz updated_at "NOT NULL"
    }

    logs {
        int4 id PK "NOT NULL, auto-increment"
        varchar category "varchar(80), NOT NULL, indexed ix_logs_category"
        varchar level "varchar(20), NOT NULL"
        text message "NOT NULL"
        varchar actor "varchar(255), NOT NULL"
        json details "NOT NULL"
        timestamptz created_at "NOT NULL"
    }

    notifications {
        int4 id PK "NOT NULL, auto-increment"
        varchar severity "varchar(20), NOT NULL"
        text message "NOT NULL"
        bool read "NOT NULL"
        timestamptz created_at "NOT NULL"
    }

    alembic_version {
        varchar version_num PK "varchar(32), NOT NULL"
    }

    playlists ||--o{ playlist_songs : "contains (1:N via M:N bridge)"
    songs ||--o{ playlist_songs : "assigned to (1:N via M:N bridge)"
    playlists |o--o{ schedules : "scheduled by (0..1:N)"
    songs |o--o{ playback_history : "logged in (0..1:N)"
    users ||--o{ listener_requests : "submits (1:N)"
    songs |o--o{ listener_requests : "resolves (0..1:N)"
    users ||--o{ song_engagements : "creates (1:N via M:N bridge)"
    songs ||--o{ song_engagements : "receives (1:N via M:N bridge)"
    ai_tasks |o--o{ ai_logs : "emits (0..1:N)"
    ai_tasks |o--o{ ai_decisions : "proposes (0..1:N)"
```

---

## PostgreSQL Enum Types

| Enum Name | Values | Used By |
| :--- | :--- | :--- |
| `stationmode` | `AUTOPILOT`, `MANUAL` | `system_state.mode` |
| `userrole` | `ADMIN`, `RJ`, `VIEWER`, `PRODUCER`, `GUEST` | `users.role` |

---

## Discovered Foreign Key Relationships & Cardinality

| Parent Table | Child Table | Foreign Key Column | Nullable | On Delete | Cardinality |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `playlists` | `playlist_songs` | `playlist_id` | No | `CASCADE` | One-to-Many (`1:N`) |
| `songs` | `playlist_songs` | `song_id` | No | `CASCADE` | One-to-Many (`1:N`) |
| `playlists` | `schedules` | `playlist_id` | Yes | `NO ACTION` | Optional One-to-Many (`0..1:N`) |
| `songs` | `playback_history` | `song_id` | Yes | `NO ACTION` | Optional One-to-Many (`0..1:N`) |
| `users` | `listener_requests` | `user_id` | No | `CASCADE` | One-to-Many (`1:N`) |
| `songs` | `listener_requests` | `resolved_song_id` | Yes | `SET NULL` | Optional One-to-Many (`0..1:N`) |
| `users` | `song_engagements` | `user_id` | No | `CASCADE` | One-to-Many (`1:N`) |
| `songs` | `song_engagements` | `song_id` | No | `CASCADE` | One-to-Many (`1:N`) |
| `ai_tasks` | `ai_logs` | `task_id` | Yes | `NO ACTION` | Optional One-to-Many (`0..1:N`) |
| `ai_tasks` | `ai_decisions` | `task_id` | Yes | `NO ACTION` | Optional One-to-Many (`0..1:N`) |

### Conceptual Many-to-Many (`M:N`) & One-to-One (`1:1`) Summary
- **Many-to-Many (`M:N`) via Junction Tables:**
  1. `playlists` ↔ `songs` via `playlist_songs` (`UNIQUE(playlist_id, song_id)` + `position`).
  2. `users` ↔ `songs` via `song_engagements` (`UNIQUE(user_id, song_id, kind)` for `like`, `fire`, `upvote`).
- **One-to-One (`1:1`):** No strict database-level `1:1` foreign keys exist in the schema (`system_state` and `ai_dj_settings` act as configuration/state tables without foreign keys).

---

## Standalone / Unlinked Tables (No Foreign Key Constraints)

| Table | Purpose |
| :--- | :--- |
| `advertisements` | Advertiser audio assets (`file_path` unique) |
| `ai_conversations` | RJ AI chat session history (`session_id` indexed) |
| `ai_memory` | Persistent key-value store (`UNIQUE(namespace, memory_key)`) |
| `ai_dj_settings` | Legacy/existing AI DJ configuration table present in PostgreSQL (`voice_id`, `language`, `frequency`, `volume`, flags) |
| `system_state` | Station mode (`AUTOPILOT`/`MANUAL`), volume, emergency state |
| `logs` | Operational and security audit logs |
| `notifications` | Operator notifications |
| `alembic_version` | Schema migration tracker (`c832ac8ef9a1`) |
