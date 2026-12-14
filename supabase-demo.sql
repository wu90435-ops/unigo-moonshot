create schema if not exists unigo_demo;
revoke all on schema unigo_demo from public;

create table if not exists unigo_demo.state (
    id integer primary key check (id = 1),
    version bigint not null,
    data text not null
);

revoke all on table unigo_demo.state from public;
