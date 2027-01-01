-- Variables substituted by Hive before the statement runs.
SET hivevar:sales_db=retail_sales;
SET hivevar:run_date=2024-01-31;
USE ${hivevar:sales_db};

INSERT OVERWRITE TABLE ${hivevar:sales_db}.daily_orders PARTITION (order_date = '${hivevar:run_date}')
SELECT o.order_id, o.customer_id, o.total
FROM ${sales_db}.orders_${hiveconf:region_suffix} o
WHERE o.order_date = '${hivevar:run_date}' AND o.owner = '${env:USER}' AND o.host = '${system:user.name}';
