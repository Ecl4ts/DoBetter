// Service worker: opens the side panel from the toolbar button and forwards
// keyboard shortcuts (chrome.commands) to it. All the work happens in the panel.

const enablePanel = () => chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
chrome.runtime.onInstalled.addListener(enablePanel);
chrome.runtime.onStartup.addListener(enablePanel);
enablePanel();

chrome.commands.onCommand.addListener((command, tab) => {
  if (command === "_execute_action") return; // Chrome opens the panel itself
  const windowId = tab?.windowId;
  // A shortcut counts as a user gesture, so the panel may be opened here.
  if (windowId !== undefined) chrome.sidePanel.open({ windowId }).catch(() => {});
  const deliver = (attempt) => {
    chrome.runtime
      .sendMessage({ source: "chess-helper-background", type: "command", command, windowId })
      .catch(() => {
        // The panel may still be loading after being opened just now.
        if (attempt < 10) setTimeout(() => deliver(attempt + 1), 300);
      });
  };
  deliver(0);
});
