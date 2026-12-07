from django.urls import re_path

from . import consumers

websocket_urlpatterns = [
    re_path(r"^ws/atelier/(?P<dossier_id>\d+)/$", consumers.AtelierConsumer.as_asgi()),
    re_path(r"^ws/notifications/$", consumers.NotificationsConsumer.as_asgi()),
]
