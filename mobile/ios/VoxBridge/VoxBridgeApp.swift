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
    @Environment(\.scenePhase) private var scenePhase
    @State private var address = ""
    @State private var origin: URL?
    @State private var message = ""

    private let navy = Color(red: 6/255, green: 18/255, blue: 38/255)
    @FocusState private var editing: Bool
    private let cyan = Color(red: 49/255, green: 196/255, blue: 250/255)
    private let warning = Color(red: 1, green: 170/255, blue: 187/255)

    private func connect() {
        guard let components = URLComponents(string: address.trimmingCharacters(in: .whitespacesAndNewlines)),
              components.scheme == "https", components.host?.isEmpty == false,
              components.user == nil, components.password == nil,
              components.query == nil, components.fragment == nil,
              components.path.isEmpty || components.path == "/",
              let url = components.url else {
            message = "Usa una dirección HTTPS sin credenciales, rutas ni parámetros."
            editing = true
            UIAccessibility.post(notification: .announcement, argument: message)
            return
        }
        message = ""
        origin = url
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
            Text("Conecta a tu servidor").font(.title3.bold()).accessibilityAddTraits(.isHeader)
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
            if !message.isEmpty {
                Text(message).font(.footnote).foregroundStyle(warning).padding(.top, 6)
            }
            Button(action: connect) {
                Text("Conectar").font(.headline).frame(maxWidth: .infinity, minHeight: 54)
                    .background(Color(red: 6/255, green: 101/255, blue: 220/255), in: RoundedRectangle(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color(red: 64/255, green: 156/255, blue: 1)))
            }.buttonStyle(.plain).padding(.top, 16)
        }
        .padding(.horizontal, 18).padding(.vertical, 20)
        .background(Color(red: 16/255, green: 36/255, blue: 64/255), in: RoundedRectangle(cornerRadius: 18))
        .overlay(RoundedRectangle(cornerRadius: 18).stroke(Color(red: 52/255, green: 84/255, blue: 119/255)))
    }

    var body: some View {
        VStack(spacing: 0) {
            if let origin {
                HStack {
                    Spacer()
                    Button("Cerrar servidor") { self.origin = nil }.font(.caption).foregroundStyle(Color(red: 0.62, green: 0.78, blue: 1))
                }.padding(.horizontal).padding(.vertical, 4)
                CallWebView(origin: origin)
            } else {
                GeometryReader { bounds in
                    ScrollView {
                        VStack(spacing: 0) {
                            soundMark
                            Text("VoxBridge").font(.largeTitle.bold()).padding(.top, 8)
                            Text("Habla sin barreras").font(.body).foregroundStyle(cyan).padding(.top, 2)
                            serverCard.padding(.top, 32)
                            Text("Usa solo la dirección HTTPS de tu equipo o de tu organización.")
                                .font(.subheadline).multilineTextAlignment(.center)
                                .foregroundStyle(Color(red: 185/255, green: 201/255, blue: 222/255))
                                .padding(.top, 18)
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
                if phase == .background { origin = nil }
            }
            .onReceive(NotificationCenter.default.publisher(for: AVAudioSession.interruptionNotification)) { event in
                if let raw = event.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt,
                   AVAudioSession.InterruptionType(rawValue: raw) == .began { origin = nil }
            }
    }
}

struct CallWebView: UIViewRepresentable {
    let origin: URL

    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate {
        let origin: URL
        init(origin: URL) { self.origin = origin }
        func allowed(_ url: URL?) -> Bool {
            guard let url else { return false }
            return url.scheme == "https" && url.user == nil && url.password == nil &&
                url.host?.lowercased() == origin.host?.lowercased() &&
                (url.port ?? 443) == (origin.port ?? 443)
        }
        func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            decisionHandler(allowed(navigationAction.request.url) ? .allow : .cancel)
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
    func makeCoordinator() -> Coordinator { Coordinator(origin: origin) }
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
        view.load(URLRequest(url: origin.appendingPathComponent("mobile", isDirectory: true)))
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
