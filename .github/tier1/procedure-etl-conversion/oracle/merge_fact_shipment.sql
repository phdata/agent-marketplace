CREATE OR REPLACE PROCEDURE dw.merge_fact_shipment (p_since IN DATE) AS
BEGIN
    MERGE INTO dw.fact_shipment t
    USING (
        SELECT s.shipment_id, s.order_id, p.product_key, s.shipped_qty, TRUNC(s.shipped_at) AS ship_date
        FROM stage.shipment s
        JOIN dw.dim_product p ON p.product_id = s.product_id
        WHERE s.shipped_at >= p_since
    ) src
    ON (t.shipment_id = src.shipment_id)
    WHEN MATCHED THEN UPDATE SET t.shipped_qty = src.shipped_qty, t.ship_date = src.ship_date
    WHEN NOT MATCHED THEN INSERT (shipment_id, order_id, product_key, shipped_qty, ship_date)
        VALUES (src.shipment_id, src.order_id, src.product_key, src.shipped_qty, src.ship_date);
    COMMIT;
END merge_fact_shipment;
/
