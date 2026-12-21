-- Synthetic procedures written for the marketplace's tier 1 smoke run. Not real client SQL.
CREATE OR REPLACE PROCEDURE dw.load_dim_product AS
BEGIN
    INSERT INTO dw.dim_product (product_id, product_name, category_name, list_price)
    SELECT p.product_id, INITCAP(p.product_name), NVL(c.category_name, 'Unknown'), p.list_price
    FROM stage.product p
    LEFT JOIN stage.category c ON c.category_id = p.category_id;
    COMMIT;
END load_dim_product;
/
