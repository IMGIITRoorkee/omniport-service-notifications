import os
import logging

from firebase_admin import _http_client, exceptions, messaging
from django.conf import settings
from urllib3.exceptions import InvalidHeader
from urllib3.util import Retry

from notifications.constants import FCM_QUOTA_RETRY_DELAY
from notifications.models import Notification

logger = logging.getLogger('notifications')

# Errors after which a token will never receive a push again
DEAD_TOKEN_ERRORS = (
    messaging.UnregisteredError,
    messaging.SenderIdMismatchError,
)

# Errors that pass on their own, so the same push can be sent again later
RETRY_ERRORS = (
    exceptions.ResourceExhaustedError,
    exceptions.UnavailableError,
    exceptions.InternalError,
)

# The library would repeat a failed request 4 times within the call, sleeping
# for as long as FCM asks each time, on top of the retries of the tasks
_http_client.DEFAULT_RETRY_CONFIG.status = 0


def fcm_push_multicast(notification_id, tokens):
    """
    FCM message push to specific tokens, reporting the result for each token
    :param notification_id: Notification id.
    :param tokens: Specific tokens of clients to push the notification to.
    :return: BatchResponse in the order of the tokens, or None if nothing
    could be sent
    """

    try:
        notification = Notification.objects.get(id=notification_id)
        app_config = notification.category.app_config

    except Notification.DoesNotExist:
        logger.exception(f'Notification #{notification_id} does not exist')
        return None

    # FCM only accepts string values in the data map
    payload = {
        key: '' if value is None else str(value)
        for key, value in (notification.data or {}).items()
    }

    base_notification = messaging.Notification(
        title=payload.get('title') or notification.category.name,
        body=notification.template,
    )
    android_conf = messaging.AndroidConfig(
        notification=messaging.AndroidNotification(
            click_action=notification.android_onclick_activity or None
        )
    )
    apns_conf = messaging.APNSConfig(
        payload=messaging.APNSPayload(
            aps=messaging.Aps(sound='default')
        )
    )

    if app_config is not None and app_config.assets is not None:
        icon_url = os.path.join(
            settings.STATIC_URL,
            app_config.base_urls.static,
            'assets',
            app_config.assets.logo,
        )
    else:
        icon_url = os.path.join(
                settings.STATIC_URL,
                'notifications',
                settings.DISCOVERY.get_app_configuration(
                    'notifications'
                ).base_urls.static,
                'bell_icon.svg'
        )

    webpush_conf = messaging.WebpushConfig(
        notification=messaging.WebpushNotification(
            icon=icon_url,
            actions=[
                messaging.WebpushNotificationAction(
                    action=notification.web_onclick_url,
                    title=f'Open {notification.web_onclick_url}'
                )
            ]
        )
    )

    message = messaging.MulticastMessage(
        data=payload,
        notification=base_notification,
        android=android_conf,
        apns=apns_conf,
        webpush=webpush_conf,
        tokens=tokens
    )

    try:
        # send_multicast used FCM's batch endpoint, which Google shut down
        return messaging.send_each_for_multicast(message, dry_run=False)
    except Exception:
        logger.exception(f'Could not push notification #{notification_id}')
        return None


def retry_delay(error):
    """
    Tell how long FCM wants to be left alone after an error
    :param error: One of RETRY_ERRORS
    :return: seconds, or 0 if it did not say
    """

    delay = 0
    if isinstance(error, exceptions.ResourceExhaustedError):
        delay = FCM_QUOTA_RETRY_DELAY

    # There is no response when FCM could not be reached
    if error.http_response is not None:
        try:
            delay = Retry().get_retry_after(error.http_response) or delay
        except InvalidHeader:
            pass

    return delay


def fcm_validate(tokens):
    """
    Send a dry run message to the tokens, which delivers nothing but reports
    the tokens that FCM no longer accepts
    :param tokens: list of FCM tokens, at most 500
    :return: BatchResponse in the order of the tokens, or None if the check
    could not be made
    """

    message = messaging.MulticastMessage(
        data={'type': 'validate'},
        tokens=tokens,
    )
    try:
        return messaging.send_each_for_multicast(message, dry_run=True)
    except Exception:
        logger.exception('Could not validate tokens')
        return None
