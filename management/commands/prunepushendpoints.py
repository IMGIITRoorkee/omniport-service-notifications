from django.core.management.base import BaseCommand

from notifications.models import PushDevice
from notifications.utils.fcm import (
    DEAD_TOKEN_ERRORS,
    fcm_validate,
)

# Most tokens that FCM accepts in one multicast message
VALIDATE_BATCH_SIZE = 500


class Command(BaseCommand):
    """
    This class describes the command to be executed
    """

    help = """Delete the push tokens that FCM reports will never receive a
    push again, found by sending every token a dry run message, which delivers
    nothing. Direct sends already delete the dead tokens they hit, so this
    catches the ones of people who are rarely sent anything. Meant to be run
    weekly.
    Usage: django-admin prunepushendpoints [--dry-run]
    """

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        verb = 'Would delete' if dry_run else 'Deleted'

        devices = list(PushDevice.objects.only('person_id', 'token'))

        dead = unchecked = 0
        for i in range(0, len(devices), VALIDATE_BATCH_SIZE):
            batch = devices[i:i + VALIDATE_BATCH_SIZE]
            response = fcm_validate([device.token for device in batch])
            if response is None:
                unchecked += len(batch)
                continue

            for device, result in zip(batch, response.responses):
                if isinstance(result.exception, DEAD_TOKEN_ERRORS):
                    dead += 1
                    self.stdout.write(
                        f'{verb} the dead token of person {device.person_id}'
                    )
                    if not dry_run:
                        # Only if the device has not replaced its token since
                        PushDevice.objects.filter(token=device.token).delete()

        self.stdout.write(
            f'{verb} {dead} dead tokens out of {len(devices)}'
        )
        if unchecked:
            self.stderr.write(
                f'{unchecked} tokens could not be checked with FCM'
            )
