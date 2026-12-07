PREFIX ?= $(HOME)/.local
BINDIR := $(PREFIX)/bin

.PHONY: install uninstall test deps

install:
	@mkdir -p "$(BINDIR)"
	install -m 0755 macnotify.py "$(BINDIR)/macnotify"
	@echo "Installed $(BINDIR)/macnotify"
	@command -v grrr >/dev/null || echo "Note: growlrrr not found. Run 'make deps' (or sends fall back to osascript)."

deps:
	brew install moltenbits/tap/growlrrr

uninstall:
	rm -f "$(BINDIR)/macnotify"

test:
	python3 -m unittest discover -s tests -v
