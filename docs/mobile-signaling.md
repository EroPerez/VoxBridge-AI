# Mobile VoIP foundation: authenticated self-hosted signaling

The optional service connects exactly two peers in an ephemeral room and
forwards WebRTC SDP/ICE messages only. It does not relay, inspect or record
media, and does not provide NAT traversal servers. Use DTLS-SRTP peer media
with the native mobile WebRTC SDK; deploy a separately reviewed TURN server
if direct connectivity fails. WebRTC client identity, permissions, local
ASR/TTS integration, audio interruption and native apps remain open.

Install `requirements-signaling.txt`. Generate a random admin token in a
private file; no tokens should appear in command-line arguments or logs:

```sh
umask 077
python -c 'import secrets; print(secrets.token_urlsafe(48))' > signaling-admin.token
python -m voxbridge.signaling --admin-token-file signaling-admin.token
```

By default the service listens only on 127.0.0.1:9443. A non-loopback bind
requires an explicitly configured TLS certificate and private key. Use a
trusted certificate for your host; clients must verify the server certificate.
Do not expose an unauthenticated service. The admin token is separate from
the peer credentials. Only the trusted room creator needs it.

## Protocol

1. POST /rooms with Authorization: Bearer ADMIN. Returns a random room ID,
   separate short-lived caller/callee tokens, and expiry.
2. Share only the appropriate peer token through an authenticated channel.
   Each peer connects to wss://HOST:9443/rooms/ROOM/caller or /callee with the
   corresponding Authorization: Bearer PEER_TOKEN header.
3. Both peers receive `{"type":"ready"}` when connected.
4. Caller sends `{"type":"offer","sdp":"v=0..."}`. Callee responds with
   `{"type":"answer","sdp":"v=0..."}`.
5. After offer, both may send `{"type":"ice","candidate":"candidate:...","sdpMid":"audio","sdpMLineIndex":0}`.
6. Either peer sends `{"type":"end"}` or disconnects. The room closes and
   both credentials become invalid. Admin DELETE /rooms/ROOM can also close it.

Room TTL is 20 minutes, maximum 100 active rooms, 300 signaling messages per
peer, 64 KiB per message. Binary and arbitrary message types are rejected.
There is no persistence, room search or telemetry. No support for
renegotiation/reconnect in the initial contract; create a new room for a
new call. Tests execute actual authenticated WebSocket connections and
offer/answer/ICE forwarding locally; they are not actual WebRTC media or
mobile device tests.
