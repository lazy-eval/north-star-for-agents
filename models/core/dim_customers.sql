select
    c.id    as customer_id,
    c.email as email,
    c.city  as city
from {{ source('shop', 'customers') }} as c
