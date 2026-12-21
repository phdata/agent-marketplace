-- Synthetic procedures written for the marketplace's tier 1 smoke run. Not real client SQL.
CREATE PROCEDURE dbo.usp_load_dim_customer
AS
BEGIN
    SET NOCOUNT ON;
    INSERT INTO dw.dbo.dim_customer (customer_id, full_name, email, region_code)
    SELECT c.customer_id, c.first_name + ' ' + c.last_name, LOWER(c.email), r.region_code
    FROM stage.dbo.customer c
    JOIN stage.dbo.region r ON r.region_id = c.region_id
    WHERE c.is_active = 1;
END
GO
