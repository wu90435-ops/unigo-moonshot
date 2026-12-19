begin;

create table if not exists unigo_members.line_bindings (
    channel_id text not null,
    line_subject text not null,
    source_id text not null unique references unigo_members.imported_members(source_id),
    bound_at timestamptz not null default now(),
    primary key (channel_id, line_subject)
);

create table if not exists unigo_members.line_sessions (
    session_token text primary key,
    channel_id text not null,
    line_subject text not null,
    binding_code text unique,
    binding_expires_at timestamptz not null,
    expires_at timestamptz not null
);

alter table unigo_members.line_bindings enable row level security;
alter table unigo_members.line_sessions enable row level security;
revoke all on unigo_members.line_bindings, unigo_members.line_sessions from public, anon, authenticated;

create table if not exists unigo_members.line_binding_throttle (
    singleton boolean primary key check (singleton),
    window_start timestamptz not null,
    failures integer not null
);

alter table unigo_members.line_binding_throttle enable row level security;
revoke all on unigo_members.line_binding_throttle from public, anon, authenticated;

commit;
