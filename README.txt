GILLA DISCORD BOT — SILLY DEVELOPMENT DEPLOYMENT
================================================

This package is prepared for Silly Development's Python hosting. It runs as a normal long-lived Discord bot process; it does not need a web port or a keep-alive website.

FEATURES
--------
/find gilla       Create a signup post in your configured signup channel.
/cancel search    Cancel your open search and delete its signup post.
/link             Save your Meta username.
/view             View a member's linked Meta username.
/setup            Administrator-only setup for the signup channel, ping role, and private category.

The signup post has a green join/leave counter and a red Cancel Search button. Only its creator can cancel it. Once enough people join, the bot creates a private text channel. The creator can use Done or Cancel there; the channel is also deleted after 24 hours. No moderation commands are included.

DEPLOY TO SILLY DEVELOPMENT
---------------------------
1. Extract this ZIP. Do not upload your .env file or any bot token.
2. Create a NEW, empty, PUBLIC GitHub repository. Silly Development's Git deploy flow fetches public repositories unless you connect a private Git account in the panel.
3. Upload these files to the top level of the repository: bot.py, requirements.txt, .env.example, .gitignore, and README.txt.
4. In Silly Development, create a server and choose the Python runtime.
5. Link the GitHub repository to the server (or upload the files using the file manager/SFTP).
6. Open the server's Startup settings and set the main/startup file to: bot.py
7. In the server's Variables/Environment settings, add:
      DISCORD_TOKEN = YOUR NEW DISCORD BOT TOKEN
      GUILD_ID = YOUR DISCORD SERVER ID (optional, recommended while testing)
      DATABASE_PATH = gilla_bot.sqlite3
8. Save the variables, deploy/reinstall if required, then press Start. Watch the Console. A successful login prints "Logged in as ...".

DEPENDENCIES
------------
Silly Development installs packages from requirements.txt during deployment. Do not upload a local .venv, __pycache__, or node_modules folder.

DISCORD DEVELOPER PORTAL
-----------------------
Enable Server Members Intent for the bot. Invite it with the bot and applications.commands scopes. Give it only the permissions it needs: View Channels, Send Messages, Embed Links, Read Message History, Manage Channels, and Manage Messages.

DATABASE / SAVED SETTINGS
-------------------------
The bot stores setup settings, Meta links, and signup records in gilla_bot.sqlite3 in its project directory. A consistent snapshot of the database you uploaded with this project is included as gilla_bot.sqlite3, so your current setup, linked Meta usernames, and signup history are carried over. Silly Development's server disk is the bot's persistent project storage. Do not delete gilla_bot.sqlite3 when updating the code. Keep a backup before major changes. Never run two copies of the bot against the same SQLite database at once.

SECURITY
--------
A bot token that has ever been shared in a chat, screenshot, or repository should be reset in Discord Developer Portal > Application > Bot. Put the replacement token only in the Silly Development environment variables. Never commit .env.

LOCAL TESTING
-------------
Windows: py -m pip install -r requirements.txt, then py bot.py.
Linux/macOS: python3 -m pip install -r requirements.txt, then python3 bot.py.
