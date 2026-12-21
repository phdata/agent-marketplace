CREATE PROCEDURE dbo.usp_load_fact_orders
    @load_date DATE
AS
BEGIN
    SET NOCOUNT ON;
    SELECT o.order_id, o.customer_id, SUM(l.quantity * l.unit_price) AS net_amount
    INTO #order_totals
    FROM stage.dbo.orders o
    JOIN stage.dbo.order_line l ON l.order_id = o.order_id
    WHERE o.order_date = @load_date
    GROUP BY o.order_id, o.customer_id;

    MERGE dw.dbo.fact_orders AS t
    USING (
        SELECT ot.order_id, d.customer_key, ot.net_amount
        FROM #order_totals ot
        JOIN dw.dbo.dim_customer d ON d.customer_id = ot.customer_id
    ) AS s
    ON t.order_id = s.order_id
    WHEN MATCHED THEN UPDATE SET t.customer_key = s.customer_key, t.net_amount = s.net_amount
    WHEN NOT MATCHED THEN INSERT (order_id, customer_key, net_amount) VALUES (s.order_id, s.customer_key, s.net_amount);
END
GO
