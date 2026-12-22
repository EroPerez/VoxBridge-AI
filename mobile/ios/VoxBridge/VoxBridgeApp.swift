import SwiftUI
import WebKit
import AVFAudio

@main
struct VoxBridgeApp: App {
    var body: some Scene {
        WindowGroup { LauncherView() }
    }
}

struct LauncherView: View {
    @StateObject private var discovery = PCDiscovery()
    @Environment(\.scenePhase) private var scenePhase
    @AppStorage("serverOrigin") private var saved = ""
    @State private var configuring = false
    @State private var joining = false
    @State private var destination = ""
    @State private var address = ""
    @State private var origin: URL?
    @State private var message = ""
    @State private var loadFailure: Bool?
    @State private var connecting = 0
    @Environment(\.openURL) private var openURL

    private let navy = Color(red: 6/255, green: 18/255, blue: 38/255)
    @FocusState private var editing: Bool
    private let cyan = Color(red: 49/255, green: 196/255, blue: 250/255)
    private let warning = Color(red: 1, green: 170/255, blue: 187/255)

    private func settings(join: Bool) {
        address = saved
        joining = join
        message = ""
        configuring = true
    }

    private func connect() {
        guard let components = URLComponents(string: address.trimmingCharacters(in: .whitespacesAndNewlines)),
              components.scheme == "https", components.host?.isEmpty == false,
              components.user == nil, components.password == nil,
              components.query == nil, components.fragment == nil,
              (1...65535).contains(components.port ?? 443),
              ["", "/", "/mobile/"].contains(components.percentEncodedPath) else {
            message = "Usa una dirección HTTPS sin credenciales, rutas ni parámetros."
            editing = true
            UIAccessibility.post(notification: .announcement, argument: message)
            return
        }
        message = ""
        var base = components
        base.path = ""
        guard let url = base.url else { return }
        saved = url.absoluteString
        configuring = false
        if joining { origin = url }
    }

    private var soundMark: some View {
        Canvas { context, size in
            let cx = size.width / 2, cy = size.height / 2
            for i in 0..<16 {
                let x = 45 + CGFloat(i) * (cx - 50) / 15
                let h = 2 + 14 * (1 - Double(i) / 16) * abs(sin(Double(i) * 0.64))
                for center in [cx - x, cx + x] {
                    let rect = CGRect(x: center - 1, y: cy - CGFloat(h) - 1, width: 2, height: CGFloat(h) * 2 + 2)
                    context.fill(Path(roundedRect: rect, cornerRadius: 1),
                                 with: .color(cyan.opacity(Double(160 - i * 9) / 255)))
                }
            }
            let colors = Gradient(colors: [Color(red: 29/255, green: 204/255, blue: 1),
                                           Color(red: 0, green: 118/255, blue: 236/255)])
            for (i, height) in [18, 32, 48, 32, 18].enumerated() {
                let x = cx + CGFloat((i - 2) * 12)
                let rect = CGRect(x: x - 3.5, y: cy - CGFloat(height + 7) / 2, width: 7, height: CGFloat(height + 7))
                context.fill(Path(roundedRect: rect, cornerRadius: 3.5),
                             with: .linearGradient(colors, startPoint: CGPoint(x: x, y: cy - 26),
                                                   endPoint: CGPoint(x: x, y: cy + 26)))
            }
        }.frame(height: 64).accessibilityHidden(true)
    }

    private var serverCard: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("Configuración").font(.title3.bold()).accessibilityAddTraits(.isHeader)
            Text("Dirección del servidor").font(.subheadline.weight(.semibold))
                .foregroundStyle(Color(red: 193/255, green: 211/255, blue: 235/255))
                .padding(.top, 18).accessibilityHidden(true)
            TextField("Dirección del servidor", text: $address,
                      prompt: Text("https://servidor:9443").foregroundColor(Color(red: 168/255, green: 189/255, blue: 217/255)))
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .keyboardType(.URL).submitLabel(.go).onSubmit(connect).focused($editing)
                .onChange(of: address) { _ in message = "" }
                .padding(12).frame(minHeight: 52)
                .background(Color(red: 8/255, green: 24/255, blue: 46/255), in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).stroke(message.isEmpty ? (editing ? cyan : Color(red: 69/255, green: 105/255, blue: 143/255)) : warning))
                .padding(.top, 7)
            Button(discovery.label) { discovery.search { address = $0 } }
                .tint(cyan).frame(minHeight: 44).onDisappear { discovery.stop() }
            if !message.isEmpty {
                Text(message).font(.footnote).foregroundStyle(warning).padding(.top, 6)
            }
            Button(action: connect) {
                Text(joining ? "Guardar y conectar" : "Guardar").font(.headline).frame(maxWidth: .infinity, minHeight: 54)
                    .background(Color(red: 6/255, green: 101/255, blue: 220/255), in: RoundedRectangle(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color(red: 64/255, green: 156/255, blue: 1)))
            }.buttonStyle(.plain).padding(.top, 16)
        }
        .padding(.horizontal, 18).padding(.vertical, 20)
        .background(Color(red: 16/255, green: 36/255, blue: 64/255), in: RoundedRectangle(cornerRadius: 18))
        .overlay(RoundedRectangle(cornerRadius: 18).stroke(Color(red: 52/255, green: 84/255, blue: 119/255)))
    }

    private func option(_ title: String, _ detail: String, _ icon: String,
                        action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 14) {
                Image(systemName: icon).foregroundStyle(cyan).frame(width: 24)
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).font(.headline)
                    Text(detail).font(.subheadline).foregroundStyle(Color(red: 185/255, green: 201/255, blue: 222/255))
                }.frame(maxWidth: .infinity, alignment: .leading)
                Image(systemName: "chevron.right").foregroundStyle(cyan)
            }
            .multilineTextAlignment(.leading).padding(16)
            .background(Color(red: 16/255, green: 36/255, blue: 64/255), in: RoundedRectangle(cornerRadius: 16))
            .overlay(RoundedRectangle(cornerRadius: 16).stroke(Color(red: 52/255, green: 84/255, blue: 119/255)))
        }.buttonStyle(.plain)
    }

    private func launch(_ path: String) {
        destination = path
        settings(join: true)
        if !saved.isEmpty { connect() }
    }

    private func loadFailureCard(certificate: Bool, retry: @escaping () -> Void) -> some View {
        VStack(spacing: 12) {
            Text(certificate ? "Certificado no confiado" : "No se pudo conectar")
                .font(.title3.bold())
            Text(certificate
                    ? "El teléfono todavía no confía en el certificado del servidor. Descárgalo con el botón siguiente, comprueba su origen en el PC e instálalo para darle confianza."
                    : "Revisa que el servidor esté iniciado y que la dirección sea correcta.")
                .font(.subheadline).multilineTextAlignment(.center)
                .foregroundStyle(Color(red: 193/255, green: 211/255, blue: 235/255))
            if certificate, let origin {
                // One tap instead of typing the address: the browser opens the
                // server's public certificate URL and handles the download itself.
                Button("Descargar certificado") { openURL(origin.appendingPathComponent("ca.crt")) }
                    .frame(maxWidth: .infinity, minHeight: 50)
                    .background(Color(red: 6/255, green: 101/255, blue: 220/255), in: RoundedRectangle(cornerRadius: 12))
            }
            Button("Reintentar", action: retry)
                .frame(maxWidth: .infinity, minHeight: 50)
                .background(Color(red: 6/255, green: 101/255, blue: 220/255), in: RoundedRectangle(cornerRadius: 12))
            Button("Volver al inicio") { origin = nil; loadFailure = nil }
                .frame(minHeight: 44).tint(cyan)
        }
        .padding(24)
        .frame(maxWidth: 440)
        .background(Color(red: 16/255, green: 36/255, blue: 64/255), in: RoundedRectangle(cornerRadius: 18))
        .overlay(RoundedRectangle(cornerRadius: 18).stroke(Color(red: 52/255, green: 84/255, blue: 119/255)))
        .padding(.horizontal, 18)
    }

    private var home: some View {
        VStack(spacing: 12) {
            option("Llamada VoxBridge", saved.isEmpty ? "Configura tu servidor para entrar" : saved, "phone") {
                launch("call.html")
            }
            option("Asistir a una reunión", "Subtítulos · En persona o con otro dispositivo", "captions.bubble") {
                launch("listen.html#meeting")
            }
            option("Escuchar y traducir", "Audio externo · Texto y voz", "headphones") {
                launch("listen.html")
            }
            option("Mi PC", "Vinculación · Subtítulos y control", "desktopcomputer") {
                launch("listen.html#pair")
            }
            Button("Configuración") { settings(join: false) }.frame(minHeight: 48).tint(cyan)
        }
    }

    private var preferences: some View {
        VStack(spacing: 12) {
            serverCard
            Text("Usa solo la dirección HTTPS de tu equipo o de tu organización.")
                .font(.subheadline).multilineTextAlignment(.center)
                .foregroundStyle(Color(red: 185/255, green: 201/255, blue: 222/255))
            Button("Volver al inicio") { configuring = false }.frame(minHeight: 44).tint(cyan)
            if !saved.isEmpty {
                Button("Olvidar servidor", role: .destructive) {
                    saved = ""
                    address = ""
                    configuring = false
                }.frame(minHeight: 44)
            }
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            if let origin {
                ZStack {
                    VStack(spacing: 0) {
                        HStack {
                            Spacer()
                            Button("Cerrar servidor") { self.origin = nil; loadFailure = nil }.font(.caption).foregroundStyle(Color(red: 0.62, green: 0.78, blue: 1))
                        }.padding(.horizontal).padding(.vertical, 4)
                        CallWebView(origin: origin, destination: destination) { certificate in
                            loadFailure = certificate
                        }
                    }
                    if let certificate = loadFailure {
                        loadFailureCard(certificate: certificate, retry: {
                            loadFailure = nil
                            connecting += 1
                        })
                    }
                }
                .id(connecting)
            } else {
                GeometryReader { bounds in
                    ScrollView {
                        VStack(spacing: 0) {
                            soundMark
                            Text("VoxBridge").font(.largeTitle.bold()).padding(.top, 8)
                            Text("Habla sin barreras").font(.body).foregroundStyle(cyan).padding(.top, 2)
                            if configuring { preferences.padding(.top, 32) }
                            else { home.padding(.top, 28) }
                        }
                        .frame(maxWidth: 440).padding(.horizontal, 18).padding(.vertical, 24)
                        .frame(maxWidth: .infinity, minHeight: bounds.size.height)
                    }.scrollDismissesKeyboard(.interactively)
                }
                .background(LinearGradient(colors: [Color(red: 9/255, green: 33/255, blue: 61/255), navy,
                                                      Color(red: 4/255, green: 16/255, blue: 34/255)],
                                           startPoint: .top, endPoint: .bottom).ignoresSafeArea())
            }
        }.background(navy.ignoresSafeArea()).preferredColorScheme(.dark)
            .onChange(of: scenePhase) { phase in
                // Do not continue capturing a call in the background.
                if phase == .background { origin = nil; loadFailure = nil }
            }
            .onReceive(NotificationCenter.default.publisher(for: AVAudioSession.interruptionNotification)) { event in
                if let raw = event.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt,
                   AVAudioSession.InterruptionType(rawValue: raw) == .began { origin = nil; loadFailure = nil }
            }
    }
}

struct CallWebView: UIViewRepresentable {
    let origin: URL
    let destination: String
    var onFailure: ((Bool) -> Void)?

    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate {
        let origin: URL
        var onFailure: ((Bool) -> Void)?
        init(origin: URL) { self.origin = origin }
        func allowed(_ url: URL?) -> Bool {
            guard let url else { return false }
            return url.scheme == "https" && url.user == nil && url.password == nil &&
                url.host?.lowercased() == origin.host?.lowercased() &&
                (url.port ?? 443) == (origin.port ?? 443)
        }
        func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            let ok = allowed(navigationAction.request.url)
            decisionHandler(ok ? .allow : .cancel)
            // A blocked web navigation must not leave a silent dark screen.
            let scheme = navigationAction.request.url?.scheme
            if !ok && (scheme == "https" || scheme == "http") &&
                (navigationAction.targetFrame == nil || navigationAction.targetFrame?.isMainFrame == true) {
                onFailure?(false)
            }
        }
        // A failed load must never leave a silent dark screen: report the cause.
        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                     withError error: Error) {
            onFailure?(isCertificateError(error))
        }
        private func isCertificateError(_ error: Error) -> Bool {
            let code = (error as NSError).code
            return code == NSURLErrorServerCertificateUntrusted || code == NSURLErrorSecureConnectionFailed ||
                code == -1202 || code == -1206
        }
        func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                     initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                     decisionHandler: @escaping (WKPermissionDecision) -> Void) {
            let expectedPort = self.origin.port ?? 443
            let actualPort = origin.port == 0 ? 443 : origin.port
            let trusted = origin.protocol == "https" && origin.host.lowercased() == self.origin.host?.lowercased() &&
                actualPort == expectedPort && frame.isMainFrame && type == .microphone
            decisionHandler(trusted ? .prompt : .deny)
        }
    }
    func makeCoordinator() -> Coordinator {
        let coordinator = Coordinator(origin: origin)
        coordinator.onFailure = onFailure
        return coordinator
    }
    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.allowsInlineMediaPlayback = true
        config.mediaTypesRequiringUserActionForPlayback = .all
        let view = WKWebView(frame: .zero, configuration: config)
        view.isOpaque = false
        view.backgroundColor = UIColor(red: 6/255, green: 18/255, blue: 38/255, alpha: 1)
        view.scrollView.backgroundColor = view.backgroundColor
        view.navigationDelegate = context.coordinator
        view.uiDelegate = context.coordinator
        let base = origin.appendingPathComponent("mobile", isDirectory: true)
        view.load(URLRequest(url: URL(string: destination, relativeTo: base)?.absoluteURL ?? base))
        return view
    }
    func updateUIView(_ uiView: WKWebView, context: Context) {}
    static func dismantleUIView(_ uiView: WKWebView, coordinator: Coordinator) {
        uiView.evaluateJavaScript("window.dispatchEvent(new Event('pagehide'))")
        uiView.stopLoading()
        uiView.navigationDelegate = nil
        uiView.uiDelegate = nil
        uiView.loadHTMLString("", baseURL: nil)
    }
}

final class PCDiscovery: NSObject, ObservableObject, NetServiceBrowserDelegate, NetServiceDelegate {
    @Published var label = "Buscar PC en la red"
    private var browser: NetServiceBrowser?
    private var services: [NetService] = []
    private var found: ((String) -> Void)?

    func stop() {
        browser?.stop()
        browser = nil
        services.forEach { $0.stop() }
        services.removeAll()
        found = nil
        label = "Buscar PC en la red"
    }

    func search(_ result: @escaping (String) -> Void) {
        stop()
        found = result
        label = "Buscando…"
        let current = NetServiceBrowser()
        browser = current
        current.delegate = self
        current.searchForServices(ofType: "_voxbridge._tcp.", inDomain: "local.")
        DispatchQueue.main.asyncAfter(deadline: .now() + 8) { [weak self] in
            guard let self, self.browser === current else { return }
            self.stop()
            self.label = "Sin resultados · Reintentar"
        }
    }

    func netServiceBrowser(_ browser: NetServiceBrowser, didFind service: NetService, moreComing: Bool) {
        guard browser === self.browser else { return }
        services.append(service)
        service.delegate = self
        service.resolve(withTimeout: 5)
    }

    func netServiceDidResolveAddress(_ sender: NetService) {
        guard services.contains(sender), sender.port > 0 else { return }
        for data in sender.addresses ?? [] {
            guard data.count == MemoryLayout<sockaddr_in>.size else { continue }
            var addr = sockaddr_in()
            _ = withUnsafeMutableBytes(of: &addr) { data.copyBytes(to: $0) }
            guard addr.sin_family == AF_INET else { continue }
            let ip = UInt32(bigEndian: addr.sin_addr.s_addr)
            guard ip >> 24 == 10 || ip >> 20 == 0xac1 || ip >> 16 == 0xc0a8 else { continue }
            let host = String(cString: inet_ntoa(addr.sin_addr))
            found?("https://\(host):\(sender.port)")
            stop()
            label = "Comprueba la dirección con tu PC"
            return
        }
    }
}
