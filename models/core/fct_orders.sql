select
    o.id          as order_id,
    o.customer_id as customer_id,
    o.total       as order_total,
    o.created_at  as ordered_at
from {{ source('shop', 'orders') }} as o
where o.status <> 'test'
