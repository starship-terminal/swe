import Foundation
#if canImport(UIKit)
import ObjectiveC
import UIKit
import WebKit
#endif

/// WebKit's form bar: the up, down and Done row it puts over the keyboard
/// whenever a field in the page has focus. On the iPhone (G18) the shell
/// takes it away, so the composer sits right on the keys and a hardware
/// keyboard shows nothing over the page. There is no public switch for it:
/// the shell gives WebKit's content view a subclass whose
/// `inputAccessoryView` is nil, the runtime workaround other WebKit hosts
/// use. When the runtime no longer offers what that needs, the bar stays
/// and the layout counts its height instead (`KeyboardInset.reserved`).
public enum FormBar: Equatable, Sendable {
    /// The bar is gone.
    case removed
    /// The bar stays, and why.
    case kept(FormBarKept)

    public var isKept: Bool {
        if case .kept = self { return true }
        return false
    }
}

/// Why the form bar stayed.
public enum FormBarKept: String, Equatable, Sendable {
    /// The host asked to keep it (`sessionWebKeepFormBar`, a check of the
    /// fallback layout).
    case asked
    /// No WebKit content view under the web view's scroll view: WebKit
    /// renamed or moved it.
    case noContentView
    /// The content view no longer overrides `inputAccessoryView` (every
    /// view answers it, from `UIResponder`): WebKit draws the bar some
    /// other way, which the swap cannot reach.
    case noAccessoryView
    /// The runtime would not make or register the subclass.
    case noSubclass
    /// Not an iPhone or iPad: WebKit shows no form bar on the Mac.
    case notTouch
}

/// The choice between taking the bar away and keeping it, as a pure
/// function of what the runtime offered, so every fallback has a test.
public enum FormBarPlan {
    /// The class name WebKit's content view has had since iOS 8. A class
    /// whose name starts with it is taken as the content view (WebKit has
    /// shipped `WKContentView` subclasses before).
    public static let contentViewPrefix = "WKContent"
    /// The prefix of the subclass the shell makes.
    public static let subclassPrefix = "SWEShellNoFormBar_"

    /// - Parameters:
    ///   - keep: the host asked to keep the bar.
    ///   - contentViewClass: the content view's class name, nil when none
    ///     was found.
    ///   - answersAccessoryView: the content view's class overrides
    ///     `inputAccessoryView` (its getter is not `UIResponder`'s own).
    ///   - madeSubclass: the subclass that answers nil was made (or was
    ///     already registered).
    public static func decide(keep: Bool, contentViewClass: String?, answersAccessoryView: Bool,
                              madeSubclass: Bool) -> FormBar {
        if keep { return .kept(.asked) }
        guard let name = contentViewClass,
              name.hasPrefix(contentViewPrefix) || name.hasPrefix(subclassPrefix)
        else { return .kept(.noContentView) }
        guard answersAccessoryView else { return .kept(.noAccessoryView) }
        guard madeSubclass else { return .kept(.noSubclass) }
        return .removed
    }
}

#if canImport(UIKit)
/// Takes WebKit's form bar away from one web view, guarded at every step.
@MainActor
public enum FormBarRemover {
    /// Removes the bar from `webView` unless `keep`, and says what it did.
    /// Calling it again on the same view changes nothing.
    @discardableResult
    public static func apply(to webView: WKWebView, keep: Bool = false) -> FormBar {
        let content = contentView(of: webView)
        let name = content.map { NSStringFromClass(type(of: $0)) }
        if let name, name.hasPrefix(FormBarPlan.subclassPrefix) {
            return keep ? .kept(.asked) : .removed
        }
        let selector = #selector(getter: UIResponder.inputAccessoryView)
        // Every view answers the selector (UIResponder declares it), so what
        // counts is that WebKit's class overrides it: the bar comes from that
        // override, and swapping it out is what removes the bar.
        let answers = content.map { overrides(type(of: $0), selector) } ?? false
        var subclass: AnyClass?
        if !keep, answers, let content, name?.hasPrefix(FormBarPlan.contentViewPrefix) == true {
            subclass = noBarClass(for: type(of: content), selector: selector)
        }
        let plan = FormBarPlan.decide(keep: keep, contentViewClass: name, answersAccessoryView: answers,
                                      madeSubclass: subclass != nil)
        if plan == .removed, let content, let subclass {
            object_setClass(content, subclass)
        }
        shellLog.debug("form bar \(String(describing: plan), privacy: .public)")
        return plan
    }

    /// Whether `base` (or a superclass below `UIResponder`) has its own
    /// implementation of `selector`.
    static func overrides(_ base: AnyClass, _ selector: Selector) -> Bool {
        guard let mine = class_getMethodImplementation(base, selector),
              let responders = class_getMethodImplementation(UIResponder.self, selector) else { return false }
        return mine != responders
    }

    /// WebKit's content view: the first view under the scroll view whose
    /// class name starts with `WKContent`.
    static func contentView(of webView: WKWebView) -> UIView? {
        webView.scrollView.subviews.first {
            let name = NSStringFromClass(type(of: $0))
            return name.hasPrefix(FormBarPlan.contentViewPrefix) || name.hasPrefix(FormBarPlan.subclassPrefix)
        }
    }

    /// How tall the bar is, for the layout that keeps it; nil while WebKit
    /// has not made it (it does when a field first takes focus).
    static func barHeight(of webView: WKWebView) -> Double? {
        guard let height = contentView(of: webView)?.inputAccessoryView?.bounds.height, height > 0 else { return nil }
        return Double(height)
    }

    /// `base`'s subclass whose `inputAccessoryView` is nil, made once per
    /// process; nil when the runtime refuses any step.
    private static func noBarClass(for base: AnyClass, selector: Selector) -> AnyClass? {
        let name = FormBarPlan.subclassPrefix + NSStringFromClass(base)
        if let made = NSClassFromString(name) { return made }
        guard let method = class_getInstanceMethod(base, selector),
              let types = method_getTypeEncoding(method),
              let made = objc_allocateClassPair(base, name, 0)
        else { return nil }
        let none: @convention(block) (AnyObject) -> AnyObject? = { _ in nil }
        guard class_addMethod(made, selector, imp_implementationWithBlock(none), types) else {
            objc_disposeClassPair(made)
            return nil
        }
        objc_registerClassPair(made)
        return made
    }
}
#endif
