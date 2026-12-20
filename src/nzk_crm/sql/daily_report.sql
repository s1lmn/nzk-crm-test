WITH first_prepayments AS (
    SELECT booking_id, MIN(occurred_at) AS first_paid_at
    FROM payments
    WHERE payment_type = 'prepayment'
    GROUP BY booking_id
),
sales AS (
    SELECT bookings.house_nights
    FROM first_prepayments
    JOIN bookings ON bookings.id = first_prepayments.booking_id
    WHERE bookings.created_at IS NOT NULL
      AND (bookings.cancelled_at IS NULL OR bookings.cancelled_at > first_paid_at)
      AND first_paid_at >= :day_start_utc
      AND first_paid_at < :day_end_utc
)
SELECT
    :report_date AS report_date,
    (
        SELECT COUNT(*)
        FROM leads
        WHERE occurred_at >= :day_start_utc AND occurred_at < :day_end_utc
    ) AS unique_leads,
    COUNT(*) AS first_prepayments,
    COALESCE(SUM(house_nights), 0) AS sold_house_nights
FROM sales;
