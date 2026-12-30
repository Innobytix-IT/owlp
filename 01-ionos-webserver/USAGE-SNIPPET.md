Auf der Website, dort wo bisher `IlijaNetwork.join(...)` aufgerufen wird,
kommt einfach ein vierter Parameter dazu:

```js
await IlijaNetwork.join(
    capabilities,
    onPeerMessage,      // wie bisher
    onNetworkUpdate,    // wie bisher
    (peerId, msg) => {  // NEU: Chat-Nachrichten
        if (msg.type === 'chat_broadcast') {
            zeigeNachrichtImChat(msg.sender_name || peerId, msg.text, msg.channel);
        } else if (msg.type === 'chat_direct') {
            zeigePrivateNachricht(peerId, msg.text);
        }
    }
);

// Senden:
IlijaNetwork.broadcastChat('Hallo an alle im Netz', 'general', 'Manuel');
IlijaNetwork.sendChatDirect(peerId, 'Hallo, nur an dich');
```
