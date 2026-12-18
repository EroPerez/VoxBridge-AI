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

    var body: some View {
        VStack {
            if let origin {
                HStack {
                    Text("VoxBridge").font(.headline)
                    Spacer()
                    Button("Cerrar") { self.origin = nil }
                }.padding(.horizontal)
                CallWebView(origin: origin)
            } else {
                VStack(alignment: .leading, spacing: 20) {
                    Text("VoxBridge").font(.largeTitle.bold())
                    Text("Conecta al servidor personal por HTTPS. Comprueba que pertenece a tu equipo o a tu organización.")
                        .foregroundStyle(.secondary)
                    TextField("https://voxbridge.example:9443", text: $address)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                        .keyboardType(.URL).textFieldStyle(.roundedBorder)
                    Button("Conectar") {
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
                    }.buttonStyle(.borderedProminent)
                    if !message.isEmpty { Text(message).foregroundStyle(.red) }
                    Spacer()
                }.padding(24)
            }
        }.preferredColorScheme(.dark)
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
