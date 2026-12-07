# Consumers WebSocket — un canal par dossier (atelier) et un canal par
# utilisateur (notifications). Les événements sont poussés par les vues
# REST via channel_layer.group_send (voir crm/realtime.py), pas générés ici.

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from .models import Dossier
from .permissions import peut_voir_atelier


class AtelierConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        user = self.scope["user"]
        if not user or not user.is_authenticated:
            await self.close(code=4401)
            return
        self.dossier_id = int(self.scope["url_route"]["kwargs"]["dossier_id"])
        if not await self._peut_voir():
            await self.close(code=4403)
            return
        self.group_name = f"atelier_{self.dossier_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    @database_sync_to_async
    def _peut_voir(self):
        try:
            dossier = Dossier.objects.get(pk=self.dossier_id)
        except Dossier.DoesNotExist:
            return False
        return peut_voir_atelier(self.scope["user"], dossier)

    async def disconnect(self, code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    # Appelé pour les messages envoyés avec {"type": "atelier.event", ...}
    async def atelier_event(self, event):
        await self.send_json(event["payload"])


class NotificationsConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        user = self.scope["user"]
        if not user or not user.is_authenticated:
            await self.close(code=4401)
            return
        self.group_name = f"user_{user.id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def notification_event(self, event):
        await self.send_json(event["payload"])
