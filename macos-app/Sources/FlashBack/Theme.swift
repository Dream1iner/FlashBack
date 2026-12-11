import AppKit
import CoreImage
import QuartzCore
import SwiftUI

/// Dark by default; Light only when the user picks it with the toolbar button.
enum Theme: String {
    case dark, light

    private static let key = "theme"

    static var current: Theme {
        Theme(rawValue: UserDefaults.standard.string(forKey: key) ?? "") ?? .dark
    }

    var appearance: NSAppearance? {
        NSAppearance(named: self == .dark ? .darkAqua : .aqua)
    }

    var other: Theme { self == .dark ? .light : .dark }

    fileprivate func save() { UserDefaults.standard.set(rawValue, forKey: Theme.key) }
}

/// Switches the theme with a page-turn: a picture of the window in the old
/// theme curls away and shows the window already redrawn in the new one.
/// With "Reduce motion" on, it just cross-fades.
@MainActor
final class ThemeSwitcher: ObservableObject {
    @Published private(set) var theme = Theme.current
    private var busy = false

    static func applySaved() { NSApp.appearance = Theme.current.appearance }

    func toggle() {
        guard !busy else { return }
        let next = theme.other
        next.save()
        theme = next

        guard let window = NSApp.keyWindow ?? NSApp.windows.first(where: { $0.isVisible }),
              let frameView = window.contentView?.superview ?? window.contentView,
              let before = Self.snapshot(window, frameView) else {
            NSApp.appearance = next.appearance
            return
        }
        busy = true

        // A borderless window on top, showing the old look, hides the redraw.
        let cover = NSWindow(contentRect: window.frame, styleMask: .borderless,
                             backing: .buffered, defer: false)
        cover.isOpaque = false
        cover.backgroundColor = .clear
        cover.hasShadow = false
        cover.ignoresMouseEvents = true
        cover.isReleasedWhenClosed = false
        cover.colorSpace = window.colorSpace      // same colour matching as the window
        let view = NSView(frame: NSRect(origin: .zero, size: window.frame.size))
        view.wantsLayer = true
        view.layerUsesCoreImageFilters = true
        let layer = view.layer!
        layer.cornerRadius = 10
        layer.masksToBounds = true
        layer.contentsGravity = .resize
        layer.contents = before
        cover.contentView = view
        window.addChildWindow(cover, ordered: .above)

        NSApp.appearance = next.appearance

        // Give SwiftUI a moment to redraw in the new theme, then turn the page.
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) { [weak self] in
            frameView.layoutSubtreeIfNeeded()
            let finish = {
                window.removeChildWindow(cover)
                cover.orderOut(nil)
                self?.busy = false
            }
            guard let after = Self.snapshot(window, frameView) else { finish(); return }

            guard !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion,
                  let curl = CIFilter(name: "CIPageCurlWithShadowTransition") else {
                // A plain cross-fade: Core Animation only, colours untouched.
                let fade = CATransition()
                fade.type = .fade
                fade.duration = 0.35
                CATransaction.begin()
                CATransaction.setCompletionBlock(finish)
                layer.add(fade, forKey: kCATransition)
                layer.contents = after
                CATransaction.commit()
                return
            }

            // Core Animation runs the curl on the GPU. Fast; the colours hold
            // because the window has no translucent (vibrancy) areas left:
            // those are blended by the window server with whatever is behind
            // the window, which no snapshot of the window itself contains, so
            // they jumped the moment the snapshot covered the window.
            curl.setDefaults()
            curl.setValue(-0.35 * Double.pi, forKey: kCIInputAngleKey)    // from the lower right corner
            curl.setValue(160, forKey: kCIInputRadiusKey)
            let transition = CATransition()
            transition.filter = curl
            transition.duration = 0.75
            transition.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
            CATransaction.begin()
            CATransaction.setCompletionBlock(finish)
            layer.add(transition, forKey: kCATransition)
            layer.contents = after
            CATransaction.commit()
        }
    }

    /// The window as the window server has it (our own window needs no
    /// screen-recording permission); falls back to drawing the views.
    private static func snapshot(_ window: NSWindow, _ view: NSView) -> CGImage? {
        if let image = CGWindowListCreateImage(.null, .optionIncludingWindow,
                                               CGWindowID(window.windowNumber),
                                               [.boundsIgnoreFraming, .bestResolution]),
           image.width > 1 {
            return image
        }
        guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return nil }
        view.cacheDisplay(in: view.bounds, to: rep)
        return rep.cgImage
    }
}

/// Sun in the dark theme, moon in the light one: the icon shows where it takes you.
struct ThemeButton: View {
    @ObservedObject var switcher: ThemeSwitcher

    var body: some View {
        Button {
            switcher.toggle()
        } label: {
            Label(switcher.theme == .dark ? "Light Theme" : "Dark Theme",
                  systemImage: switcher.theme == .dark ? "sun.max" : "moon")
        }
        .help(switcher.theme == .dark ? "Switch to the light theme" : "Switch to the dark theme")
    }
}
