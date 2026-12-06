create table if not exists orders_stat (
    id varchar(32) primary key,
    status varchar(32),
    amount decimal(12, 2)
);

create table if not exists order_stats_snapshot (
    status varchar(32),
    cnt int,
    snapshot_at timestamp default current_timestamp
);

merge into orders_stat (id, status, amount) key (id) values ('1', 'NEW', 10.00);
merge into orders_stat (id, status, amount) key (id) values ('2', 'NEW', 20.00);
merge into orders_stat (id, status, amount) key (id) values ('3', 'PAID', 30.00);
