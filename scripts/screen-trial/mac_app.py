"""The same throwaway window as app.py, for the Mac: its buttons do nothing but write a line to a log."""
import sys

import AppKit
import objc

LOG = open(sys.argv[1], "a", buffering=1)
AFTER = {"New letter": "New letter started", "Send": "Sent", "Delete all": "Deleted", "Next page": "Page 2 of 3", "": "?"}


class Letters(AppKit.NSObject):
    def pressed_(self, sender):
        name = sender.title()
        LOG.write("\t".join(("click", name or "(no name)", self.to.stringValue(), self.message.stringValue())) + "\n")
        self.status.setStringValue_(AFTER.get(name, name))

    def controlTextDidChange_(self, note):
        if note.object() is self.password:
            LOG.write("password filled\n")

    @objc.python_method
    def show(self):
        style = AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
        self.window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(((200, 200), (500, 420)), style, AppKit.NSBackingStoreBuffered, False)
        self.window.setTitle_("Letters")
        top = [380]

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
