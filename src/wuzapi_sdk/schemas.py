from typing import Any, Optional

from pydantic import BaseModel, ConfigDict


class WuzapiMessageInfo(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ID: Optional[str] = None
    Chat: Optional[str] = None
    Sender: Optional[str] = None
    SenderAlt: Optional[str] = None
    RecipientAlt: Optional[str] = None
    PushName: Optional[str] = None
    Timestamp: Optional[Any] = None
    Type: Optional[str] = None
    IsFromMe: bool = False
    IsGroup: bool = False

    def sender_jid(self) -> str:
        """Prefer the real WhatsApp phone JID (SenderAlt) over an anonymized @lid Sender."""
        if self.SenderAlt and "@s.whatsapp.net" in self.SenderAlt:
            return self.SenderAlt
        return self.Sender or self.SenderAlt or ""


class WuzapiExtendedTextMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: Optional[str] = None


class WuzapiMessageContent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    conversation: Optional[str] = None
    extendedTextMessage: Optional[WuzapiExtendedTextMessage] = None

    def text(self) -> Optional[str]:
        if self.conversation:
            return self.conversation
        if self.extendedTextMessage:
            return self.extendedTextMessage.text
        return None


class WuzapiEventData(BaseModel):
    model_config = ConfigDict(extra="ignore")

    Info: Optional[WuzapiMessageInfo] = None
    Message: Optional[WuzapiMessageContent] = None
    IsFromMe: bool = False


class WuzapiWebhookPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Optional[str] = None
    instanceName: Optional[str] = None
    userID: Optional[str] = None
    event: Optional[WuzapiEventData] = None
