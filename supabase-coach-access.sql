begin;

create table if not exists unigo_members.coach_access (
    user_id uuid primary key references auth.users(id) on delete cascade,
    coach_id integer not null unique check (coach_id between 0 and 2)
);
alter table unigo_members.coach_access enable row level security;
revoke all on unigo_members.coach_access from public, anon, authenticated;

create or replace function public.unigo_current_coach()
returns integer
language sql stable security definer set search_path = ''
as $$
    select a.coach_id
    from unigo_members.coach_access a
    join auth.users u on u.id = a.user_id
    where a.user_id = auth.uid() and u.email_confirmed_at is not null;
$$;
revoke all on function public.unigo_current_coach() from public, anon, authenticated;
grant execute on function public.unigo_current_coach() to authenticated;

commit;

-- Assign a confirmed Auth user using their UID. IDs: 0 叢宇, 1 震宇, 2 Lenna.
-- insert into unigo_members.coach_access (user_id, coach_id)
-- values ('REPLACE-WITH-AUTH-USER-UID', 0);
