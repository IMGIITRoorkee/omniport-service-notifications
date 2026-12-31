USER_NOTIFICATIONS_LIMIT = 500

NOTIFICATION_AGE_LIMIT = 6 * 365 / 12

FCM_PUSH_LIMIT = 100

FCM_RETRY_DELAY = 10  # seconds, doubled for every retry

FCM_QUOTA_RETRY_DELAY = 60  # seconds, if FCM names no time itself

FCM_RETRY_DELAY_MAX = 600  # RabbitMQ takes a waiting task back after 1800

FCM_MAX_RETRIES = 10  # about an hour in total
