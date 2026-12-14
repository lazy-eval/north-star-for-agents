select
    cast(ordered_at as date) as revenue_date,
    sum(order_total)         as revenue
from {{ ref('fct_orders') }}
group by 1
