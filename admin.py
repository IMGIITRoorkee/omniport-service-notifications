from django.contrib import admin

from notifications.models import Notification
from omniport.admin.site import omnipotence


class NotificationAdmin(admin.ModelAdmin):
    """
    Show how many devices each notification was sent to
    """

    list_display = (
        'template',
        'category',
        'datetime_created',
        'devices_targeted',
        'devices_sent',
    )
    list_select_related = ('category',)
    readonly_fields = ('devices_targeted', 'devices_sent')


omnipotence.register(Notification, NotificationAdmin)
