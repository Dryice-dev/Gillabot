import os
import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = os.getenv("GUILD_ID")  # Optional: speeds up slash-command updates while testing
DB_PATH = os.getenv("DATABASE_PATH", "gilla_bot.sqlite3")
THREAD_LIFETIME = timedelta(hours=24)

intents = discord.Intents.default()
intents.members = True
intents.message_content = False

bot = commands.Bot(command_prefix="!", intents=intents)


# -------------------- Database --------------------

db = sqlite3.connect(DB_PATH)
db.row_factory = sqlite3.Row
db.execute("PRAGMA journal_mode=WAL")

db.executescript("""
CREATE TABLE IF NOT EXISTS links (
    user_id INTEGER PRIMARY KEY,
    meta_name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS searches (
    message_id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    owner_id INTEGER NOT NULL,
    topic TEXT NOT NULL,
    needed INTEGER NOT NULL,
    joined TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    thread_id INTEGER,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    guild_id INTEGER PRIMARY KEY,
    signup_channel_id INTEGER,
    ping_role_id INTEGER,
    private_category_id INTEGER
);
""")
db.commit()


def now_utc():
    return datetime.now(timezone.utc)


def get_search(message_id):
    return db.execute(
        "SELECT * FROM searches WHERE message_id = ?", (message_id,)
    ).fetchone()


def save_search(row, joined=None, status=None, thread_id=None):
    current_joined = joined if joined is not None else row["joined"]
    current_status = status if status is not None else row["status"]
    current_thread = thread_id if thread_id is not None else row["thread_id"]
    db.execute(
        "UPDATE searches SET joined=?, status=?, thread_id=? WHERE message_id=?",
        (current_joined, current_status, current_thread, row["message_id"])
    )
    db.commit()


def get_setting(guild_id, key):
    row = db.execute(f"SELECT {key} FROM settings WHERE guild_id=?", (guild_id,)).fetchone()
    return row[key] if row else None


def set_guild_settings(guild_id, signup_channel_id, ping_role_id, private_category_id):
    db.execute(
        """INSERT INTO settings (guild_id, signup_channel_id, ping_role_id, private_category_id)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(guild_id) DO UPDATE SET
             signup_channel_id=excluded.signup_channel_id,
             ping_role_id=excluded.ping_role_id,
             private_category_id=excluded.private_category_id""",
        (guild_id, signup_channel_id, ping_role_id, private_category_id)
    )
    db.commit()


def get_meta_name(user_id):
    row = db.execute("SELECT meta_name FROM links WHERE user_id=?", (user_id,)).fetchone()
    return row["meta_name"] if row else "Not linked"


def make_signup_embed(owner, topic, needed, count):
    remaining = max(0, needed - count)
    embed = discord.Embed(
        title="Looking for Gillas",
        description=f"{owner.mention} is putting a group together!",
        color=discord.Color.from_rgb(46, 204, 113),
        timestamp=now_utc()
    )
    embed.set_author(name="Gilla Group Finder", icon_url=owner.display_avatar.url)
    embed.set_thumbnail(url=owner.display_avatar.url)
    embed.add_field(name="🎮 Looking to play", value=topic, inline=False)
    embed.add_field(name="👥 Players joined", value=f"**{count} / {needed}**", inline=True)
    embed.add_field(name="📢 Spots left", value=f"**{remaining}**", inline=True)
    embed.set_footer(text="Press the green button below to join or leave the group.")
    return embed


class JoinView(discord.ui.View):
    def __init__(self, message_id: int):
        super().__init__(timeout=None)
        self.message_id = message_id
        button = discord.ui.Button(
            label="0/0",
            style=discord.ButtonStyle.success,
            custom_id=f"gilla_join:{message_id}"
        )
        button.callback = self.join_callback
        self.add_item(button)

        cancel_button = discord.ui.Button(
            label="Cancel Search",
            style=discord.ButtonStyle.danger,
            custom_id=f"gilla_cancel:{message_id}"
        )
        cancel_button.callback = self.cancel_callback
        self.add_item(cancel_button)

    async def refresh(self, message=None):
        row = get_search(self.message_id)
        if not row:
            return
        joined = [int(x) for x in row["joined"].split(",") if x]
        button = self.children[0]
        button.label = f"{len(joined)}/{row['needed']}"
        cancel_button = self.children[1]
        if row["status"] != "open":
            button.disabled = True
            cancel_button.disabled = True
        if message is None:
            channel = bot.get_channel(row["channel_id"])
            if channel:
                try:
                    message = await channel.fetch_message(self.message_id)
                except (discord.NotFound, discord.Forbidden):
                    return
        if message:
            owner = await bot.fetch_user(row["owner_id"])
            await message.edit(
                embed=make_signup_embed(owner, row["topic"], row["needed"], len(joined)),
                view=self
            )

    async def join_callback(self, interaction: discord.Interaction):
        row = get_search(self.message_id)
        if not row or row["status"] != "open":
            await interaction.response.send_message("This Gilla search is no longer open.", ephemeral=True)
            return

        joined = [int(x) for x in row["joined"].split(",") if x]
        uid = interaction.user.id

        if uid in joined:
            joined.remove(uid)
            save_search(row, joined=",".join(map(str, joined)))
            await interaction.response.defer(ephemeral=True)
            await self.refresh()
            return

        if len(joined) >= row["needed"]:
            await interaction.response.send_message("This Gilla search is already full.", ephemeral=True)
            return

        joined.append(uid)
        save_search(row, joined=",".join(map(str, joined)))

        if len(joined) >= row["needed"]:
            save_search(get_search(self.message_id), status="creating")
            await interaction.response.defer(ephemeral=True)
            await self.refresh()
            await create_gilla_private_channel(self.message_id)
        else:
            await interaction.response.defer(ephemeral=True)
            await self.refresh()


    async def cancel_callback(self, interaction: discord.Interaction):
        row = get_search(self.message_id)
        if not row or row["status"] != "open":
            await interaction.response.send_message(
                "This Gilla search is no longer open.",
                ephemeral=True
            )
            return

        if interaction.user.id != row["owner_id"]:
            await interaction.response.send_message(
                "Only the person who started this search can cancel it.",
                ephemeral=True
            )
            return

        save_search(row, status="cancelled")
        await interaction.response.send_message(
            "Your Gilla search was cancelled and its signup message was deleted.",
            ephemeral=True
        )
        try:
            await interaction.message.delete()
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass


class PrivateChannelControls(discord.ui.View):
    def __init__(self, channel_id: int, owner_id: int):
        super().__init__(timeout=None)
        self.channel_id = channel_id
        self.owner_id = owner_id

    async def finish(self, interaction: discord.Interaction, action: str):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Only the person who started this search can use these buttons.",
                ephemeral=True
            )
            return
        await interaction.response.send_message(
            f"Gilla channel {action} and will now be deleted.",
            ephemeral=True
        )
        try:
            channel = interaction.guild.get_channel(self.channel_id) or await bot.fetch_channel(self.channel_id)
            await channel.delete(reason=f"Gilla group {action} by organizer")
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass

    @discord.ui.button(label="Done", style=discord.ButtonStyle.success)
    async def done(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.finish(interaction, "completed")

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.finish(interaction, "cancelled")


async def create_gilla_private_channel(message_id: int):
    row = get_search(message_id)
    if not row or row["status"] != "creating":
        return

    guild = bot.get_guild(row["guild_id"])
    if guild is None:
        try:
            guild = await bot.fetch_guild(row["guild_id"])
        except discord.HTTPException:
            return

    category_id = get_setting(row["guild_id"], "private_category_id")
    category = guild.get_channel(category_id) if category_id else None
    if not isinstance(category, discord.CategoryChannel):
        save_search(get_search(message_id), status="failed")
        return

    participant_ids = list(dict.fromkeys([row["owner_id"]] + [int(x) for x in row["joined"].split(",") if x]))
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True,
            manage_channels=True, manage_messages=True
        )
    }
    for user_id in participant_ids:
        member = guild.get_member(user_id)
        if member is None:
            try:
                member = await guild.fetch_member(user_id)
            except discord.HTTPException:
                continue
        overwrites[member] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True,
            attach_files=True, embed_links=True
        )

    safe_topic = "".join(c for c in row["topic"] if c.isalnum() or c in " -_")[:35].strip()
    channel_name = f"gilla-{safe_topic or 'group'}"[:90].lower().replace(" ", "-")
    try:
        private_channel = await guild.create_text_channel(
            name=channel_name,
            category=category,
            overwrites=overwrites,
            topic=f"Private Gilla group. Organizer ID: {row['owner_id']}. Automatically deleted after 24 hours.",
            reason="Gilla signup filled"
        )

        mentions = " ".join(f"<@{uid}>" for uid in participant_ids)
        lines = ["**Players:**"]
        for user_id in participant_ids:
            try:
                user = await bot.fetch_user(user_id)
                meta = discord.utils.escape_markdown(get_meta_name(user_id))
                lines.append(f"• {user.mention} — **Meta:** `{meta}`")
            except discord.HTTPException:
                lines.append(f"• <@{user_id}> — **Meta:** `Not linked`")

        await private_channel.send(
            f"{mentions}\n"
            f"# Gilla group ready!\n"
            f"**Topic:** {row['topic']}\n\n"
            f"{chr(10).join(lines)}\n\n"
            f"This private channel will be automatically deleted in 24 hours. "
            f"The person who started the search can use **Done** or **Cancel** to delete it sooner.",
            view=PrivateChannelControls(private_channel.id, row["owner_id"]),
            allowed_mentions=discord.AllowedMentions(users=True)
        )
        save_search(get_search(message_id), status="complete", thread_id=private_channel.id)
        signup_channel = guild.get_channel(row["channel_id"])
        if signup_channel:
            try:
                signup_message = await signup_channel.fetch_message(message_id)
                view = JoinView(message_id)
                await view.refresh(signup_message)
            except discord.HTTPException:
                pass
        asyncio.create_task(delete_channel_later(private_channel.id, now_utc() + THREAD_LIFETIME))
    except (discord.Forbidden, discord.HTTPException) as exc:
        save_search(get_search(message_id), status="failed")
        print(f"Could not create Gilla private channel: {exc}")


async def delete_channel_later(channel_id: int, expires_at: datetime):
    delay = max(0, (expires_at - now_utc()).total_seconds())
    await asyncio.sleep(delay)
    try:
        channel = await bot.fetch_channel(channel_id)
        await channel.delete(reason="Gilla group reached its 24-hour limit")
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        pass


# -------------------- Slash command groups --------------------

find_group = app_commands.Group(name="find", description="Find people to play with")


@find_group.command(name="gilla", description="Create a Gilla signup message")
@app_commands.describe(how_many="How many other players you need", topic="What you are looking to play")
@app_commands.checks.cooldown(1, 30)
async def find_gilla(interaction: discord.Interaction, how_many: app_commands.Range[int, 1, 20], topic: app_commands.Range[str, 1, 100]):
    await interaction.response.defer(ephemeral=True)
    guild_id = interaction.guild_id

    # Only allow one active Gilla search/private group per organizer at a time.
    active_rows = db.execute(
        "SELECT * FROM searches WHERE guild_id=? AND owner_id=? AND status IN ('open', 'creating', 'complete')",
        (guild_id, interaction.user.id)
    ).fetchall()
    for active_row in active_rows:
        if active_row["status"] in ("open", "creating"):
            await interaction.followup.send(
                "You already have a Gilla search running. Wait for it to fill, or cancel it before starting another.",
                ephemeral=True
            )
            return
        if active_row["status"] == "complete" and active_row["thread_id"]:
            try:
                await bot.fetch_channel(active_row["thread_id"])
                await interaction.followup.send(
                    "You already have an active Gilla group. Use **Done** or **Cancel** in its private channel before starting another search.",
                    ephemeral=True
                )
                return
            except discord.NotFound:
                db.execute(
                    "UPDATE searches SET status='closed' WHERE message_id=?",
                    (active_row["message_id"],)
                )
                db.commit()
            except discord.HTTPException:
                await interaction.followup.send(
                    "I couldn't check your previous Gilla channel. Please try again in a moment.",
                    ephemeral=True
                )
                return
    signup_channel_id = get_setting(guild_id, "signup_channel_id")
    ping_role_id = get_setting(guild_id, "ping_role_id")
    category_id = get_setting(guild_id, "private_category_id")

    if not signup_channel_id or not ping_role_id or not category_id:
        await interaction.followup.send("An admin needs to finish `/setup` first (signup channel, ping role, and private category).", ephemeral=True)
        return

    signup_channel = interaction.guild.get_channel(signup_channel_id)
    ping_role = interaction.guild.get_role(ping_role_id)
    private_category = interaction.guild.get_channel(category_id)
    if not isinstance(signup_channel, discord.TextChannel) or ping_role is None or not isinstance(private_category, discord.CategoryChannel):
        await interaction.followup.send("The saved setup is invalid. Ask an admin to run `/setup` again.", ephemeral=True)
        return

    owner = interaction.user
    embed = make_signup_embed(owner, topic, how_many, 0)
    view = JoinView(0)
    view.children[0].label = f"0/{how_many}"

    message = await signup_channel.send(
        content=ping_role.mention,
        embed=embed,
        view=view,
        allowed_mentions=discord.AllowedMentions(roles=True)
    )
    view.message_id = message.id
    view.children[0].custom_id = f"gilla_join:{message.id}"

    db.execute(
        "INSERT INTO searches (message_id, guild_id, channel_id, owner_id, topic, needed, joined, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?)",
        (message.id, guild_id, signup_channel.id, owner.id, topic, how_many, "", now_utc().isoformat())
    )
    db.commit()
    bot.add_view(view)
    await interaction.followup.send(f"Your Gilla search has been posted in {signup_channel.mention}!", ephemeral=True)




bot.tree.add_command(find_group)


cancel_group = app_commands.Group(name="cancel", description="Cancel one of your Gilla activities")


@cancel_group.command(name="search", description="Cancel your currently open Gilla search")
async def cancel_search(interaction: discord.Interaction):
    row = db.execute(
        """SELECT * FROM searches
           WHERE guild_id=? AND owner_id=? AND status='open'
           ORDER BY created_at DESC LIMIT 1""",
        (interaction.guild_id, interaction.user.id)
    ).fetchone()

    if row is None:
        await interaction.response.send_message(
            "You don't have an open Gilla search to cancel.",
            ephemeral=True
        )
        return

    save_search(row, status="cancelled")
    await interaction.response.send_message(
        "Your Gilla search was cancelled and its signup message was deleted.",
        ephemeral=True
    )

    channel = interaction.guild.get_channel(row["channel_id"])
    if channel is not None:
        try:
            message = await channel.fetch_message(row["message_id"])
            await message.delete()
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass


bot.tree.add_command(cancel_group)

@bot.tree.command(name="link", description="Link your Meta username")
@app_commands.describe(username="Your Meta username")
async def link(interaction: discord.Interaction, username: app_commands.Range[str, 1, 50]):
    username = username.strip()
    if not username or len(username) > 50:
        await interaction.response.send_message("Please enter a valid Meta username (1–50 characters).", ephemeral=True)
        return
    db.execute(
        "INSERT INTO links (user_id, meta_name) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET meta_name=excluded.meta_name",
        (interaction.user.id, username)
    )
    db.commit()
    await interaction.response.send_message(f"Your Meta username is now linked as **{discord.utils.escape_markdown(username)}**.", ephemeral=True)


@bot.tree.command(name="view", description="View a member's linked Meta username")
@app_commands.describe(member="Member whose Meta username you want to view (leave blank to view your own)")
async def view(interaction: discord.Interaction, member: discord.Member = None):
    target = member or interaction.user
    meta_name = get_meta_name(target.id)

    if meta_name == "Not linked":
        await interaction.response.send_message(
            f"{target.mention} hasn't linked a Meta username yet.",
            ephemeral=True
        )
        return

    safe_name = discord.utils.escape_markdown(meta_name)
    await interaction.response.send_message(
        f"**{target.display_name}**'s Meta username is **{safe_name}**.",
        ephemeral=True
    )


@bot.tree.command(name="setup", description="Configure Gilla signup and private channel settings")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(
    signup_channel_id="Channel ID where Gilla signup messages will be posted",
    ping_role_id="Role ID to ping for each new Gilla search",
    private_category_id="Category ID where private Gilla channels will be created"
)
async def setup(
    interaction: discord.Interaction,
    signup_channel_id: str,
    ping_role_id: str,
    private_category_id: str
):
    try:
        channel_id = int(signup_channel_id.strip())
        role_id = int(ping_role_id.strip())
        category_id = int(private_category_id.strip())
    except ValueError:
        await interaction.response.send_message("Those IDs must be numbers. Enable Developer Mode in Discord, then copy each ID.", ephemeral=True)
        return

    channel = interaction.guild.get_channel(channel_id)
    role = interaction.guild.get_role(role_id)
    category = interaction.guild.get_channel(category_id)

    if not isinstance(channel, discord.TextChannel):
        await interaction.response.send_message("I couldn't find a text channel with that ID.", ephemeral=True)
        return
    if role is None:
        await interaction.response.send_message("I couldn't find a role with that ID.", ephemeral=True)
        return
    if not isinstance(category, discord.CategoryChannel):
        await interaction.response.send_message("I couldn't find a category with that ID.", ephemeral=True)
        return

    set_guild_settings(interaction.guild_id, channel_id, role_id, category_id)
    await interaction.response.send_message(
        "**Gilla setup saved!**\n"
        f"Signup channel: {channel.mention}\n"
        f"Ping role: {role.mention}\n"
        f"Private channel category: **{discord.utils.escape_markdown(category.name)}**",
        ephemeral=True
    )


# -------------------- Startup / recovery --------------------

@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")

    # on_ready can fire more than once after a reconnect. Restore views and
    # sync slash commands only once per process.
    if getattr(bot, "_startup_recovery_complete", False):
        return
    bot._startup_recovery_complete = True

    # Re-register persistent buttons for searches that are still open or have active channels.
    open_rows = db.execute("SELECT * FROM searches WHERE status='open'").fetchall()
    for row in open_rows:
        bot.add_view(JoinView(row["message_id"]))

    active_rows = db.execute(
        "SELECT * FROM searches WHERE status='complete' AND thread_id IS NOT NULL"
    ).fetchall()
    for row in active_rows:
        bot.add_view(PrivateChannelControls(row["thread_id"], row["owner_id"]))
        expires_at = datetime.fromisoformat(row["created_at"]) + THREAD_LIFETIME
        asyncio.create_task(delete_channel_later(row["thread_id"], expires_at))

    if GUILD_ID:
        guild = discord.Object(id=int(GUILD_ID))
        bot.tree.copy_global_to(guild=guild)
        await bot.tree.sync(guild=guild)
    else:
        await bot.tree.sync()


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.CommandOnCooldown):
        message = f"Please wait {error.retry_after:.0f} seconds before using that command again."
    elif isinstance(error, app_commands.MissingPermissions):
        message = "You don't have permission to use that command."
    else:
        print(f"Slash command error: {error}")
        message = "Something went wrong while running that command."
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


if not TOKEN:
    raise RuntimeError("Missing DISCORD_TOKEN. Set it in Silly Development server variables or your local .env file.")

bot.run(TOKEN)
