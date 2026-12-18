import UIKit

final class Keyboard: UIInputViewController {
    private let preview = UITextView()
    private var selected: Handoff?
    private var timer: Timer?
    override func viewDidLoad() {
        super.viewDidLoad()
        preview.isEditable = false
        preview.isSelectable = false
        preview.font = .preferredFont(forTextStyle: .body)
        let actions = UIStackView()
        actions.distribution = .fillEqually
        for (title, action) in [("🌐", #selector(advanceToNextInputMode)), ("Preview 预览", #selector(load)),
                                 ("Insert 插入", #selector(insert)), ("⌫", #selector(erase))] {
            let b = UIButton(type: .system)
            b.setTitle(title, for: .normal)
            b.addTarget(self, action: action, for: .touchUpInside)
            actions.addArrangedSubview(b)
        }
        let stack = UIStackView(arrangedSubviews: [preview, actions])
        stack.axis = .vertical
        stack.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(stack)
        NSLayoutConstraint.activate([stack.topAnchor.constraint(equalTo: view.topAnchor),
            stack.bottomAnchor.constraint(equalTo: view.bottomAnchor), stack.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: view.trailingAnchor), actions.heightAnchor.constraint(equalToConstant: 48),
            preview.heightAnchor.constraint(greaterThanOrEqualToConstant: 100)])
    }
    private func reset() { timer?.invalidate(); selected = nil; preview.text = "" }
    override func viewWillDisappear(_ animated: Bool) { reset(); super.viewWillDisappear(animated) }
    override func textWillChange(_ textInput: UITextInput?) { reset() }
    @objc private func erase() { textDocumentProxy.deleteBackward() }
    @objc private func load() {
        reset()
        guard let value = Handoff.read(), UserDefaults.standard.string(forKey: "used") != value.id.uuidString else {
            preview.text = "Share a fresh result in FlowType · 请先在主应用中共享"; return
        }
        selected = value
        preview.text = value.text
        timer = Timer.scheduledTimer(withTimeInterval: max(0.01,value.expires.timeIntervalSinceNow), repeats: false) {
            [weak self] _ in self?.reset()
        }
    }
    @objc private func insert() {
        defer { reset() }
        guard let selected, let current = Handoff.read(), current.id == selected.id, current.text == selected.text,
              UserDefaults.standard.string(forKey: "used") != current.id.uuidString else { return }
        UserDefaults.standard.set(current.id.uuidString, forKey: "used")
        textDocumentProxy.insertText(current.text)
    }
}
