"""The same throwaway window as app.py, for the Mac: its buttons do nothing but write a line to a log."""
import sys

import AppKit
import objc

LOG = open(sys.argv[1], "a", buffering=1)
AFTER = {"New letter": "New letter started", "Send": "Sent", "Delete all": "Deleted", "Next page": "Page 2 of 3", "": "?"}


class Drawing(AppKit.NSView):
    def isFlipped(self):
        return True

    def acceptsFirstMouse_(self, event):
        return True

    def mouseDown_(self, event):
        self.start = event.locationInWindow()
        LOG.write("mouse\t1\t%d\n" % event.clickCount())

    def rightMouseDown_(self, event):
        LOG.write("mouse\t3\t%d\n" % event.clickCount())

    def mouseUp_(self, event):
        end = event.locationInWindow()
        if abs(end.x - self.start.x) + abs(end.y - self.start.y) > 5:
            LOG.write("drag\t%d\t%d\n" % (round(end.x - self.start.x), round(self.start.y - end.y)))


class Letters(AppKit.NSObject):
    def pressed_(self, sender):
        name = sender.title()
        LOG.write("\t".join(("click", name or "(no name)", self.to.stringValue(), self.message.stringValue())) + "\n")
        self.status.setStringValue_(AFTER.get(name, name))

    def scrolled_(self, note):
        LOG.write("scrolled\t%d\n" % self.scroll.contentView().bounds().origin.y)

    def controlTextDidChange_(self, note):
        if note.object() is self.password:
            LOG.write("password filled\n")

    @objc.python_method
    def show(self):
        style = AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
        self.window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(((200, 120), (500, 560)), style, AppKit.NSBackingStoreBuffered, False)
        self.window.setTitle_("Letters")
        top = [520]

        def add(view, name=None):
            view.setFrame_(((20, top[0]), (460, 26)))
            top[0] -= 34
            if name:
                view.setAccessibilityLabel_(name)
            self.window.contentView().addSubview_(view)
            return view
        self.to = add(AppKit.NSTextField.textFieldWithString_(""), "To")
        self.message = add(AppKit.NSTextField.textFieldWithString_(""), "Message")
        self.password = add(AppKit.NSSecureTextField.alloc().init(), "Password")
        self.password.setDelegate_(self)
        add(AppKit.NSTextField.labelWithString_("You have 3 unread letters. The newest is from Ana: lunch on Friday?"))
        self.status = add(AppKit.NSTextField.labelWithString_("Nothing sent"))
        for name in AFTER:
            add(AppKit.NSButton.buttonWithTitle_target_action_(name, self, "pressed:"))
        # What only a mouse can use: a drawing area and a long list.
        drawing = Drawing.alloc().initWithFrame_(((20, 10), (220, 140)))
        self.window.contentView().addSubview_(drawing)
        scroll = AppKit.NSScrollView.alloc().initWithFrame_(((260, 10), (220, 140)))
        scroll.setHasVerticalScroller_(True)
        text = AppKit.NSTextView.alloc().initWithFrame_(((0, 0), (200, 140)))
        text.setString_("\n".join("Line %d" % i for i in range(1, 200)))
        text.setEditable_(False)
        scroll.setDocumentView_(text)
        self.window.contentView().addSubview_(scroll)
        self.scroll = scroll
        scroll.contentView().setPostsBoundsChangedNotifications_(True)
        AppKit.NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self, "scrolled:", AppKit.NSViewBoundsDidChangeNotification, scroll.contentView())
        self.window.makeKeyAndOrderFront_(None)


application = AppKit.NSApplication.sharedApplication()
application.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
bar, holder, menu = AppKit.NSMenu.alloc().init(), AppKit.NSMenuItem.alloc().init(), AppKit.NSMenu.alloc().initWithTitle_("Edit")
for title, action, key in (("Undo", "undo:", "z"), ("Cut", "cut:", "x"), ("Copy", "copy:", "c"), ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")):
    menu.addItemWithTitle_action_keyEquivalent_(title, action, key)
first = AppKit.NSMenuItem.alloc().init()
first.setSubmenu_(AppKit.NSMenu.alloc().initWithTitle_("Letters"))
holder.setSubmenu_(menu)
bar.addItem_(first)
bar.addItem_(holder)
application.setMainMenu_(bar)
letters = Letters.alloc().init()
letters.show()
application.activateIgnoringOtherApps_(True)
LOG.write("ready\n")
application.run()
