# HERANCHAT deployed SQL test report

> 索引更新 2026-12-21 14:15（台北時間）｜整理基準 HeranChat **v1.9.3**（`3f5998b`）
>
> 歷史測試結果。原測試日期與環境不變，不能作為本版驗收證據。現行測試見[執行指南](README.md)。

- Date: 2026-08-24 (Asia/Taipei)
- Target: https://heranchat.demo-today.org/
- Account: demo admin session already present in browser
- Scope: deleted 19 identifiable prior test conversations before this run; retained the two empty `New Chat` entries
- Local application code: not modified during this test

## Results

| Case | Request | Result | Evidence / observation |
|---|---|---|---|
| 01 | 2025-05-19 through 2025-08-19, top 10 products by sales order count | Pass | Used `TOP 10`, explicit half-open date range ending `2025-08-20`, full `ent/site/docno` join, grouped by product code and name. Returned 10 rows. |
| 02 | Top 10 products by return count | Pass with scope note | Used `TOP 10`, grouped by `smsrb_itemno` and name, `COUNT(DISTINCT smsrb_docno)`. No date filter was requested, so none was inferred. |
| 03 | Largest unit-price difference, 2023-08-20 through 2025-08-20 | Pass | Used a CTE, full sales-header/detail join, explicit date range ending `2025-08-21`, `HAVING COUNT(DISTINCT unit_price) >= 2`, and `TOP 1`. |
| 04 | Product with smallest total return quantity | Pass with grain note | Returned one product with quantity 0. SQL used `TOP 1`, `SUM(smsrb_qty)`, and ascending order; one variant grouped by `ent/site/item/name`. |
| 05 | Sales revenue by nonblank product category | Query completed, result empty | SQL used `TOP 100`, excluded NULL/blank category values and ordered by revenue. The displayed result said no matching records. The SQL used INNER JOIN to the category master, which may reduce the population and should be reviewed. |
| 06 | Product with lowest return quantity | Pass with grain note | Returned one product with quantity 0. Used `TOP 1`, `SUM(smsrb_qty)`, and ascending order. |
| 07 | Sales amount for March and April 2025 | Pass | Used explicit half-open monthly ranges, CASE grouping, and `SUM(smdoa_035)`. Returned March `415,172,000` and April `503,386,000`. |
| 08 | Top 5 products where April 2024 sales exceed May 2024 | **Fail** | Backend trace showed SQL Server error `無效的資料行名稱 'SUM'`; the frontend reported an invalid `smdoa_loc` column and then a truncated final SQL statement. No valid query result was produced. |
| 09 | Top 5 salespeople by 2025 sales | Completed, semantic issue | Returned five rows, but ranked `其他` first with `2,286,430,000`, indicating blank/unclassified salesperson values were mapped into a business category. This violates the NULL/blank dimension policy unless explicitly requested. |
| 10 | Repeat of case 01 wording | Pass, but output differs | Used `TOP 10` and returned 10 rows, but the result included different products and execution detail count from case 01. This should be investigated for query/retry consistency. |

## Important backend evidence

For case 08, the deployment log contained an `execute_sql_query` call whose SQL began with:

```sql
SELECT TOP 5
    smdob.smdob_itemno,
    smdob.smdob_001 AS Product_Name,
    SUM(CASE WHEN smdoa.smdoa_pstdt >= '2024-04-01'
             AND smdoa.smdoa_pstdt < '2024-05-01'
             THEN smdob.smdob_005 ELSE 0 END) AS April_Sales,
    SUM(...)
```

The database returned SQL Server error 207: invalid column name `SUM`. The subsequent frontend explanation stated that the SQL was truncated. Therefore case 08 is recorded as a failed SQL-generation/recovery flow, not as a successful answer.

## Overall assessment

- 9 of 10 cases reached a displayed result or a deliberate empty-result response.
- 1 of 10 cases failed to produce a valid SQL result.
- The deployed version correctly demonstrated several generalized rules: SQL Server `TOP`, explicit date ranges, entity-code grouping, compound joins, and `HAVING` for multiple price observations.
- Remaining generalized problems visible in this run: SQL truncation/recovery, accidental category mapping for blank salesperson values, inconsistent repeated-query output, and possible population loss from unnecessary INNER JOINs.
