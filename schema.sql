Hey here is my tables schema

create table public.stops (
  id serial not null,
  route_id integer null,
  name text null,
  order_index integer null,
  geom geometry null,
  default_time time without time zone null,
  dist_from_start_m double precision null,
  constraint stops_pkey primary key (id),
  constraint stops_route_id_fkey foreign KEY (route_id) references routes (id)
) TABLESPACE pg_default;

create table public.routes (
  id serial not null,
  name text null,
  geom geometry null,
  constraint routes_pkey primary key (id)
) TABLESPACE pg_default;


but in stops table i have to enter same stops multiple times bcz one comes in multiple routes
then how can i define its defination more better and reusable 