# Mobile VoIP foundation: authenticated self-hosted signaling

The [mobile client](mobile-app.md) uses WebRTC and Web Audio in the browser or a system WebView. A call room connects two peers. The signaling socket forwards SDP and ICE messages. WebRTC carries call media directly or via a configured TURN relay. VoxBridge does not bundle a TURN server.

Separate endpoints accept authorized phrases for private inference and meeting microphone output. [Mi PC](mobile-pairing.md) also supports temporary device grants, captions and session stop requests. The [route table](runtime-reference.md) is generated from the server registrations. Model inference runs on the personal host. Physical handset acceptance remains a separate release check.

Install `locks/signaling.txt` (`pip install --require-hashes -r locks/signaling.txt`). Generate a random admin token in a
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
   corresponding Authorization: Bearer PEER_TOKEN header. Browser clients may use WebSocket subprotocols voxbridge.v1 and vb.PEER_TOKEN; only voxbridge.v1 is selected. Never log the full protocol header.
3. Both peers receive `{"type":"ready"}` when connected.
4. Caller sends `{"type":"offer","sdp":"v=0..."}`. Callee responds with
   `{"type":"answer","sdp":"v=0..."}`.
5. After offer, both may send `{"type":"ice","candidate":"candidate:...","sdpMid":"audio","sdpMLineIndex":0}`.
6. Either peer sends `{"type":"end"}` or disconnects. The room closes and
   both credentials become invalid. Admin DELETE /rooms/ROOM can also close it.

See the [generated limits](runtime-reference.md) for room lifetime, capacity and message limits. Binary and arbitrary message types are rejected.
There is no persistence, room search or telemetry. No support for
renegotiation/reconnect in the initial contract; create a new room for a
new call. Tests execute actual authenticated WebSocket connections and
offer/answer/ICE forwarding locally; they are not actual WebRTC media or
mobile device tests.
