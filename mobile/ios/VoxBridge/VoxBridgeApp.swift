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
    private let blue = Color(red: 3/255, green: 112/255, blue: 249/255)
    var body: some View {
        VStack(spacing: 0) {
            if let origin {
                HStack {
                    Spacer()
                    Button("Cerrar servidor") { self.origin = nil }.font(.caption).foregroundStyle(Color(red: 0.62, green: 0.78, blue: 1))
                }.padding(.horizontal).padding(.vertical, 4)
                CallWebView(origin: origin)
            } else {
                VStack(alignment: .leading, spacing: 20) {
                    Text("VoxBridge").font(.largeTitle.bold())
                    Text("Conecta al servidor personal por HTTPS. Comprueba que pertenece a tu equipo o a tu organización.")
                        .foregroundStyle(.secondary)
                    TextField("https://voxbridge.example:9443", text: $address)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                        .keyboardType(.URL).padding(14).background(Color(red: 0.075, green: 0.16, blue: 0.27), in: RoundedRectangle(cornerRadius: 10))
                    Button {
                        guard let components = URLComponents(string: address.trimmingCharacters(in: .whitespacesAndNewlines)),
                              components.scheme == "https", components.host != nil,
                              components.user == nil, components.password == nil,
                              components.query == nil, components.fragment == nil,
                              components.path.isEmpty || components.path == "/",
                              let url = components.url else {
                            message = "Introduce únicamente el origen HTTPS del servidor."
                            return
                        }
                        message = ""; origin = url
                    } label: {
                        Text("Conectar").font(.headline).frame(maxWidth: .infinity).frame(minHeight: 54)
                    }.buttonStyle(.borderedProminent).tint(blue).clipShape(RoundedRectangle(cornerRadius: 12))
                    if !message.isEmpty { Text(message).foregroundStyle(.red) }
                    Spacer()
                }.padding(24)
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
