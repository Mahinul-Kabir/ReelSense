# Privacy

This covers the ReelSense app for Windows and its browser extension. ReelSense has no account, no server of its own,
no ads and no tracking. Nobody behind ReelSense receives your data.

## The browser extension
- **In an open Instagram or Messenger chat** it looks for links to videos, with who sent them and when.
- **On Instagram, Facebook, YouTube, TikTok and Threads** it puts a button on the video you are watching. The address of
  that video is used to look up its status, and to summarize it when you click.
- **It sends these only to the ReelSense app on the same PC** (address 127.0.0.1), never over the internet.
- It does not collect or send the text of your messages, passwords, or your browsing history.

## The app
- It reads the chat window in front of you to find video links, with who sent them and when, and notices video links you copy.
- **Reels you summarize are sent to the AI service whose key you added**, with their caption, the interests you entered
  and short descriptions of reels you rated. For YouTube, Google gets the link. That service's own privacy terms apply.
- It looks up the links it finds on the sites they come from, and contacts GitHub, PyPI and models.dev for updates.
- Settings, summaries and encrypted AI keys stay in `%LOCALAPPDATA%\ReelSense`. Uninstalling can delete them.

Questions: open an issue at https://github.com/Mahinul-Kabir/ReelSense/issues
