#!/usr/bin/env python3
"""
TeleSocial v6 — Full-featured Telegram social media bot (local SQLite)
Features:
- Multimedia posts (text, photo, video, audio/voice, combos)
- Auto-broadcast to everyone
- Likes & "who liked"
- Comments & "who commented" and view comments
- Follow/Unfollow with who-follows lists
- Notifications on follow/like/comment
- Hashtags + Explore page
- Share button
- Admin dashboard (/admin_stats, /admin_users, /admin_posts)
- Keyboard-only main UI
"""

import sqlite3
import asyncio
from datetime import datetime
import re
import html
from telegram import (
    Update, ReplyKeyboardMarkup, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
)
from telegram.ext import (
    ApplicationBuilder, CommandHandler, MessageHandler, CallbackQueryHandler,
    ContextTypes, filters
)

# ---------- CONFIG ----------
DB_FILE = "social.db"
BOT_TOKEN = "8313822090:AAER2606OLtlo77_TyCRDyNgWG441K-2jDI"  # <-- replace
ADMIN_USER_IDS = [5536919758]  # put telegram user ids who should be admins (optional)
BROADCAST_DELAY_SECONDS = 0  # set >0 if you want small delay between broadcast sends
# ----------------------------

# ---------- DB helpers ----------
def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    # users
    c.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY,           -- telegram user_id
        username TEXT UNIQUE,
        first_name TEXT,
        bio TEXT DEFAULT '',
        joined_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # posts
    c.execute("""
    CREATE TABLE IF NOT EXISTS posts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        text TEXT,
        media_type TEXT,   -- photo, video, audio, voice, none
        file_id TEXT,
        hashtags TEXT,     -- comma separated
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # likes
    c.execute("""
    CREATE TABLE IF NOT EXISTS likes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        post_id INTEGER,
        user_id INTEGER,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(post_id, user_id)
    )
    """)

    # comments
    c.execute("""
    CREATE TABLE IF NOT EXISTS comments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        post_id INTEGER,
        user_id INTEGER,
        text TEXT,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # followers (follower_id follows following_id)
    c.execute("""
    CREATE TABLE IF NOT EXISTS followers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        follower_id INTEGER,
        following_id INTEGER,
        UNIQUE(follower_id, following_id)
    )
    """)

    # notifications for potential future persistence (optional)
    c.execute("""
    CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        type TEXT, -- follow, like, comment
        payload TEXT,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)

    conn.commit()
    conn.close()

def db_conn():
    return sqlite3.connect(DB_FILE)

# ---------- user helpers ----------
def create_user_if_missing(user):
    conn = db_conn(); c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO users (id, username, first_name) VALUES (?, ?, ?)",
              (user.id, user.username or "", user.first_name or ""))
    # update username/first_name if changed
    c.execute("UPDATE users SET username=?, first_name=? WHERE id=?",
              (user.username or "", user.first_name or "", user.id))
    conn.commit(); conn.close()

def get_user_row_by_username(username):
    conn = db_conn(); c = conn.cursor()
    c.execute("SELECT id, username, first_name, bio FROM users WHERE LOWER(username)=?", (username.lower(),))
    row = c.fetchone(); conn.close(); return row

def get_user_row(user_id):
    conn = db_conn(); c = conn.cursor()
    c.execute("SELECT id, username, first_name, bio FROM users WHERE id=?", (user_id,))
    row = c.fetchone(); conn.close(); return row

# ---------- post helpers ----------
def extract_hashtags(text):
    if not text: return []
    tags = re.findall(r"#(\w+)", text)
    return list({t.lower() for t in tags})

def save_post(user_id, text=None, media_type=None, file_id=None):
    hashtags = ",".join(extract_hashtags(text or ""))
    conn = db_conn(); c = conn.cursor()
    c.execute("INSERT INTO posts (user_id, text, media_type, file_id, hashtags, created_at) VALUES (?, ?, ?, ?, ?, ?)",
              (user_id, text or "", media_type, file_id, hashtags, datetime.utcnow()))
    pid = c.lastrowid
    conn.commit(); conn.close()
    return pid

def get_recent_posts(limit=10):
    conn = db_conn(); c = conn.cursor()
    c.execute("SELECT p.id, p.user_id, u.username, u.first_name, p.text, p.media_type, p.file_id, p.created_at FROM posts p JOIN users u ON p.user_id = u.id ORDER BY p.created_at DESC LIMIT ?", (limit,))
    rows = c.fetchall(); conn.close(); return rows

def get_posts_by_user(user_id, limit=10):
    conn = db_conn(); c = conn.cursor()
    c.execute("SELECT id, text, media_type, file_id, created_at FROM posts WHERE user_id=? ORDER BY created_at DESC LIMIT ?", (user_id, limit))
    rows = c.fetchall(); conn.close(); return rows

def get_post(post_id):
    conn = db_conn(); c = conn.cursor()
    c.execute("SELECT id, user_id, text, media_type, file_id, hashtags, created_at FROM posts WHERE id=?", (post_id,))
    row = c.fetchone(); conn.close(); return row

def search_posts_by_hashtag(tag, limit=20):
    conn = db_conn(); c = conn.cursor()
    pattern = f"%{tag.lower()}%"
    c.execute("SELECT p.id, p.user_id, u.username, p.text, p.media_type, p.file_id, p.created_at FROM posts p JOIN users u ON p.user_id = u.id WHERE LOWER(p.hashtags) LIKE ? ORDER BY p.created_at DESC LIMIT ?", (pattern, limit))
    rows = c.fetchall(); conn.close(); return rows

# ---------- like/comment/follow helpers ----------
def add_like(post_id, user_id):
    conn = db_conn(); c = conn.cursor()
    try:
        c.execute("INSERT INTO likes (post_id, user_id) VALUES (?, ?)", (post_id, user_id))
        conn.commit()
        # store notification
        post = get_post(post_id)
        if post:
            poster_id = post[1]
            add_notification(poster_id, "like", f"{user_id}|{post_id}")
            send_notification_like(poster_id, user_id, post_id)
        success = True
    except Exception:
        success = False
    conn.close(); return success

def remove_like(post_id, user_id):
    conn = db_conn(); c = conn.cursor()
    c.execute("DELETE FROM likes WHERE post_id=? AND user_id=?", (post_id, user_id))
    conn.commit(); conn.close()

def like_count(post_id):
    conn = db_conn(); c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM likes WHERE post_id=?", (post_id,))
    cnt = c.fetchone()[0]; conn.close(); return cnt

def who_liked(post_id):
    conn = db_conn(); c = conn.cursor()
    c.execute("SELECT u.id, u.username, u.first_name, l.created_at FROM likes l JOIN users u ON l.user_id = u.id WHERE l.post_id=? ORDER BY l.created_at DESC", (post_id,))
    rows = c.fetchall(); conn.close(); return rows

def add_comment(post_id, user_id, text):
    conn = db_conn(); c = conn.cursor()
    c.execute("INSERT INTO comments (post_id, user_id, text, created_at) VALUES (?, ?, ?, ?)", (post_id, user_id, text, datetime.utcnow()))
    cid = c.lastrowid; conn.commit(); conn.close()
    # notification
    post = get_post(post_id)
    if post:
        poster_id = post[1]
        add_notification(poster_id, "comment", f"{user_id}|{post_id}|{cid}")
        send_notification_comment(poster_id, user_id, post_id, text)
    return cid

def get_comments(post_id):
    conn = db_conn(); c = conn.cursor()
    c.execute("SELECT c.id, c.user_id, u.username, u.first_name, c.text, c.created_at FROM comments c JOIN users u ON c.user_id = u.id WHERE c.post_id=? ORDER BY c.created_at ASC", (post_id,))
    rows = c.fetchall(); conn.close(); return rows

def follow_user(follower_id, following_id):
    conn = db_conn(); c = conn.cursor()
    try:
        c.execute("INSERT INTO followers (follower_id, following_id) VALUES (?, ?)", (follower_id, following_id))
        conn.commit()
        # notif & send
        add_notification(following_id, "follow", f"{follower_id}|{following_id}")
        send_notification_follow(following_id, follower_id)
        ok = True
    except Exception:
        ok = False
    conn.close(); return ok

def unfollow_user(follower_id, following_id):
    conn = db_conn(); c = conn.cursor()
    c.execute("DELETE FROM followers WHERE follower_id=? AND following_id=?", (follower_id, following_id))
    conn.commit(); conn.close()

def is_following(follower_id, following_id):
    conn = db_conn(); c = conn.cursor()
    c.execute("SELECT 1 FROM followers WHERE follower_id=? AND following_id=?", (follower_id, following_id))
    r = c.fetchone(); conn.close(); return r is not None

def get_followers(user_id):
    conn = db_conn(); c = conn.cursor()
    c.execute("SELECT u.id, u.username, u.first_name FROM followers f JOIN users u ON f.follower_id = u.id WHERE f.following_id=?", (user_id,))
    rows = c.fetchall(); conn.close(); return rows

def get_following(user_id):
    conn = db_conn(); c = conn.cursor()
    c.execute("SELECT u.id, u.username, u.first_name FROM followers f JOIN users u ON f.following_id = u.id WHERE f.follower_id=?", (user_id,))
    rows = c.fetchall(); conn.close(); return rows

# ---------- notifications ----------
def add_notification(user_id, typ, payload):
    conn = db_conn(); c = conn.cursor()
    c.execute("INSERT INTO notifications (user_id, type, payload, created_at) VALUES (?, ?, ?, ?)", (user_id, typ, payload, datetime.utcnow()))
    conn.commit(); conn.close()
    
async def auto_delete_msg(msg, delay=5):
    await asyncio.sleep(delay)
    try:
        await msg.delete()
    except Exception:
        pass  # ignore if already deleted or cannot delete


async def send_notification_follow(target_user_id, follower_user_id):
    target = get_user_row(target_user_id)
    follower = get_user_row(follower_user_id)
    if not target or not follower:
        return
    # send a direct message
    try:
        text = f"👥 New follower: @{follower[1] or follower[2]}"
        await application.bot.send_message(chat_id=target_user_id, text=text)
    except Exception:
        pass

async def send_notification_like(target_user_id, liker_user_id, post_id):
    target = get_user_row(target_user_id)
    liker = get_user_row(liker_user_id)
    if not target or not liker:
        return
    try:
        text = f"❤️ @{liker[1] or liker[2]} liked your post (id {post_id})."
        await application.bot.send_message(chat_id=target_user_id, text=text)
    except Exception:
        pass

async def send_notification_comment(target_user_id, commenter_user_id, post_id, comment_text):
    target = get_user_row(target_user_id)
    commenter = get_user_row(commenter_user_id)
    if not target or not commenter:
        return
    try:
        snippet = (comment_text[:120] + "...") if comment_text and len(comment_text) > 120 else (comment_text or "")
        text = f"💬 @{commenter[1] or commenter[2]} commented on your post (id {post_id}):\n\n{snippet}"
        await application.bot.send_message(chat_id=target_user_id, text=text)
    except Exception:
        pass

# ---------- broadcast ----------
async def broadcast_post_to_everyone(poster_user, post_id, text, media_type, file_id, context: ContextTypes.DEFAULT_TYPE):
    user_ids = []
    conn = db_conn(); c = conn.cursor()
    c.execute("SELECT id FROM users")
    rows = c.fetchall(); conn.close()
    user_ids = [r[0] for r in rows]
    display_name = f"@{poster_user.username}" if poster_user.username else poster_user.first_name or "User"
    caption_base = f"👤 {display_name}\n\n{(text or '').strip()}\n\nPost ID: {post_id}"

    for uid in user_ids:
        try:
            if media_type == "photo":
                await context.bot.send_photo(chat_id=uid, photo=file_id, caption=caption_base, reply_markup=post_action_keyboard(post_id))
            elif media_type == "video":
                await context.bot.send_video(chat_id=uid, video=file_id, caption=caption_base, reply_markup=post_action_keyboard(post_id))
            elif media_type == "audio":
                await context.bot.send_audio(chat_id=uid, audio=file_id, caption=caption_base, reply_markup=post_action_keyboard(post_id))
            elif media_type == "voice":
                await context.bot.send_voice(chat_id=uid, voice=file_id, caption=caption_base, reply_markup=post_action_keyboard(post_id))
            else:
                await context.bot.send_message(chat_id=uid, text=caption_base, reply_markup=post_action_keyboard(post_id))
        except Exception as e:
            # ignore individual send failures (blocked bot, privacy, etc.)
            # optionally log
            print(f"[broadcast] failed send to {uid}: {e}")
        # optional delay (not implemented here)
    # end for

# ---------- UI & keyboards ----------
MAIN_KEYBOARD = ReplyKeyboardMarkup(
    [
        ["📸 Post", "🔍 Search"],
        ["👤 Profile", "📝 Edit Bio"],
        ["🔎 Explore", "🛠 Admin"],
        ["👥 Followers", "➡️ Following"],
        ["➕ Follow", "➖ Unfollow"]
    ],
    resize_keyboard=True
)


def post_action_keyboard(post_id):
    # Buttons: Like, Comment, WhoLiked, WhoCommented, Share
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("❤️ Like", callback_data=f"like_{post_id}"),
            InlineKeyboardButton("💬 Comment", callback_data=f"comment_{post_id}")
        ],
        [
            InlineKeyboardButton("👀 Who liked", callback_data=f"wholiked_{post_id}"),
            InlineKeyboardButton("🗨️ View comments", callback_data=f"viewcomments_{post_id}")
        ],
        [
            InlineKeyboardButton("🔗 Share", callback_data=f"share_{post_id}")
        ]
    ])
    return kb

# ---------- Bot handlers ----------
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    create_user_if_missing(user)
    await update.message.reply_text(
        f"👋 Hello {user.first_name or 'there'} — welcome to TeleSocial!\nUse the keyboard to navigate.",
        reply_markup=MAIN_KEYBOARD
    )

# Start a post flow
async def post_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    create_user_if_missing(user)
    context.user_data["awaiting_post"] = True
    await update.message.reply_text("✍️ Send your post now. You can send text, photo/video/audio, or text with media. Use #hashtag inside your text to tag.")
    
async def cmd_followers(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    rows = get_followers(uid)
    if not rows:
        return await update.message.reply_text("No followers yet.")
    lines = [f"Followers ({len(rows)}):"]
    for r in rows:
        lines.append(f"- @{r[1] or r[2]}")
    return await update.message.reply_text("\n".join(lines))


# General incoming messages: either posting flow, search, edit bio, comment text flows, or normal commands
# ---------- modified incoming_message ----------
async def incoming_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    create_user_if_missing(user)
    msg = update.message
    text = msg.text if msg.text else None

    # Quick keyboard actions with auto-delete
    if text == "📸 Post":
        sent_msg = await post_start(update, context)
        await auto_delete_msg(update.message)
        await auto_delete_msg(sent_msg)
        return

    if text == "🔍 Search":
        context.user_data["awaiting_search"] = True
        sent_msg = await update.message.reply_text("🔎 Send username to search (without @):")
        await auto_delete_msg(update.message)
        await auto_delete_msg(sent_msg)
        return

    if text == "👤 Profile":
        sent_msg = await show_profile(update, context, user.id)
        await auto_delete_msg(update.message)
        await auto_delete_msg(sent_msg)
        return

    if text == "📝 Edit Bio":
        context.user_data["awaiting_bio"] = True
        sent_msg = await update.message.reply_text("📝 Send your new bio:")
        await auto_delete_msg(update.message)
        await auto_delete_msg(sent_msg)
        return

    if text == "🔎 Explore":
        sent_msg = await explore_start(update, context)
        await auto_delete_msg(update.message)
        await auto_delete_msg(sent_msg)
        return

    if text == "🛠 Admin":
        sent_msg = await admin_ui_prompt(update, context)
        await auto_delete_msg(update.message)
        await auto_delete_msg(sent_msg)
        return

    # Search flow
    if context.user_data.get("awaiting_search"):
        q = (text or "").strip().lstrip("@")
        context.user_data["awaiting_search"] = False
        sent_msg = await do_search_and_show(update, context, q)
        await auto_delete_msg(update.message)
        await auto_delete_msg(sent_msg)
        return

    # Edit bio flow
    if context.user_data.get("awaiting_bio"):
        nb = (text or "").strip()
        conn = db_conn(); c = conn.cursor()
        c.execute("UPDATE users SET bio=? WHERE id=?", (nb, user.id)); conn.commit(); conn.close()
        context.user_data["awaiting_bio"] = False
        sent_msg = await update.message.reply_text("✅ Bio updated!", reply_markup=MAIN_KEYBOARD)
        await auto_delete_msg(update.message)
        await auto_delete_msg(sent_msg)
        return

    # Posting flow (accept media or text)
    if context.user_data.get("awaiting_post"):
        media_type = None; file_id = None; caption = None
        if msg.photo:
            media_type = "photo"; file_id = msg.photo[-1].file_id; caption = msg.caption or msg.text
        elif msg.video:
            media_type = "video"; file_id = msg.video.file_id; caption = msg.caption or msg.text
        elif msg.audio:
            media_type = "audio"; file_id = msg.audio.file_id; caption = msg.caption or msg.text
        elif msg.voice:
            media_type = "voice"; file_id = msg.voice.file_id; caption = msg.caption or msg.text
        else:
            media_type = None; file_id = None; caption = msg.text

        pid = save_post(user.id, text=caption, media_type=media_type, file_id=file_id)
        context.user_data["awaiting_post"] = False
        sent_msg = await update.message.reply_text("✅ Post saved and broadcasting to everyone...")
        await auto_delete_msg(update.message)
        await auto_delete_msg(sent_msg)
        # broadcast
        await broadcast_post_to_everyone(user, pid, caption, media_type, file_id, context)
        return

    # If message didn't match anything, remind keyboard
    sent_msg = await update.message.reply_text("Use the keyboard to navigate TeleSocial.", reply_markup=MAIN_KEYBOARD)
    await auto_delete_msg(update.message)
    await auto_delete_msg(sent_msg)

# Explore (by hashtag) entry
async def explore_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🔎 Send a hashtag to explore (e.g. #agri or agri):")
    context.user_data["awaiting_explore"] = True

# search command
async def cmd_search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.args:
        q = context.args[0].strip().lstrip("@")
        await do_search_and_show(update, context, q)
    else:
        await update.message.reply_text("Usage: /search <username>")

async def do_search_and_show(update: Update, context: ContextTypes.DEFAULT_TYPE, q):
    row = get_user_row_by_username(q)
    if not row:
        await update.message.reply_text("❌ User not found.")
        return
    uid, uname, fname, bio = row
    await show_profile_by_id(update, context, uid)

# view profile command
async def cmd_view(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /view @username")
        return
    q = context.args[0].strip().lstrip("@"); await do_search_and_show(update, context, q)

# show profile helper (own)
async def show_profile(update: Update, context: ContextTypes.DEFAULT_TYPE, user_id):
    await show_profile_by_id(update, context, user_id)

async def show_profile_by_id(update: Update, context: ContextTypes.DEFAULT_TYPE, user_id):
    row = get_user_row(user_id)
    if not row:
        await update.message.reply_text("User not found.")
        return
    uid, uname, fname, bio = row
    followers = get_followers(uid); following = get_following(uid)
    msg = f"👤 @{uname or fname}\n\nBio: {bio or 'No bio yet.'}\nFollowers: {len(followers)} - Following: {len(following)}\n\nRecent posts:"
    await update.message.reply_text(msg, reply_markup=MAIN_KEYBOARD)
    posts = get_posts_by_user(uid, limit=5)
    if not posts:
        await update.message.reply_text("— No posts yet.")
        return
    for pid, ptext, pmedia, pfile, created in posts:
        caption = f"{ptext or ''}\n\n🕰 {created}\nPost ID: {pid}"
        try:
            if pmedia == "photo":
                await application.bot.send_photo(chat_id=update.effective_chat.id, photo=pfile, caption=caption, reply_markup=post_action_keyboard(pid))
            elif pmedia == "video":
                await application.bot.send_video(chat_id=update.effective_chat.id, video=pfile, caption=caption, reply_markup=post_action_keyboard(pid))
            elif pmedia == "audio":
                await application.bot.send_audio(chat_id=update.effective_chat.id, audio=pfile, caption=caption, reply_markup=post_action_keyboard(pid))
            elif pmedia == "voice":
                await application.bot.send_voice(chat_id=update.effective_chat.id, voice=pfile, caption=caption, reply_markup=post_action_keyboard(pid))
            else:
                await update.message.reply_text(caption, reply_markup=post_action_keyboard(pid))
        except Exception as e:
            print(f"[profile send] error: {e}")

# Explore flow: accept hashtag query
async def explore_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("awaiting_explore"):
        q = (update.message.text or "").strip().lstrip("#").lower()
        context.user_data["awaiting_explore"] = False
        if not q:
            await update.message.reply_text("Send a hashtag (e.g. #rice or rice).")
            return
        rows = search_posts_by_hashtag(q, limit=20)
        if not rows:
            await update.message.reply_text("No posts with that hashtag.")
            return
        await update.message.reply_text(f"🔎 Explore results for #{q}:")
        for pid, user_id, username, ptext, pmedia, pfile, created in rows:
            caption = f"👤 @{username}\n\n{ptext or ''}\n\n🕰 {created}\nPost ID: {pid}"
            try:
                if pmedia == "photo":
                    await application.bot.send_photo(chat_id=update.effective_chat.id, photo=pfile, caption=caption, reply_markup=post_action_keyboard(pid))
                elif pmedia == "video":
                    await application.bot.send_video(chat_id=update.effective_chat.id, video=pfile, caption=caption, reply_markup=post_action_keyboard(pid))
                else:
                    await update.message.reply_text(caption, reply_markup=post_action_keyboard(pid))
            except Exception as e:
                print(f"[explore send] error: {e}")

# ---------- CallbackQuery handling for post actions ----------
async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user = query.from_user

    # like
    if data.startswith("like_"):
        post_id = int(data.split("_", 1)[1])
        ok = add_like(post_id, user.id)
        if not ok:
            # already liked: remove
            remove_like(post_id, user.id)
            await query.edit_message_reply_markup(reply_markup=post_action_keyboard(post_id))
            await query.message.reply_text("💔 Unliked.")
        else:
            cnt = like_count(post_id)
            await query.edit_message_reply_markup(reply_markup=post_action_keyboard(post_id))
            await query.message.reply_text(f"❤️ Liked. Total likes: {cnt}")

    # comment: toggle into a "commenting" state
    elif data.startswith("comment_"):
        post_id = int(data.split("_", 1)[1])
        context.user_data["commenting_post"] = post_id
        await query.message.reply_text("💬 Send your comment now (text):")

    # who liked
    elif data.startswith("wholiked_"):
        post_id = int(data.split("_", 1)[1])
        rows = who_liked(post_id)
        if not rows:
            await query.message.reply_text("No likes yet.")
            return
        text_lines = ["Users who liked:"]
        for uid, uname, fname, created in rows:
            text_lines.append(f"- @{uname or fname}")
        await query.message.reply_text("\n".join(text_lines))

    # view comments
    elif data.startswith("viewcomments_"):
        post_id = int(data.split("_", 1)[1])
        rows = get_comments(post_id)
        if not rows:
            await query.message.reply_text("No comments yet.")
            return
        out = []
        for cid, uid, uname, fname, ctext, created in rows:
            out.append(f"@{uname or fname}: {ctext}  ({created})")
        # send as one message
        await query.message.reply_text("\n\n".join(out))

    # share
    elif data.startswith("share_"):
        post_id = int(data.split("_", 1)[1])
        post = get_post(post_id)
        if not post:
            await query.message.reply_text("Post not found.")
            return
        pid, uid, ptext, pmedia, pfile, hashtags, created = post
        caption = f"{ptext or ''}\n\nShared post ID: {pid}"
        # Send to the user privately a copy they can forward or the bot suggests forwarding text
        try:
            if pmedia == "photo":
                await application.bot.send_photo(chat_id=user.id, photo=pfile, caption=caption)
            elif pmedia == "video":
                await application.bot.send_video(chat_id=user.id, video=pfile, caption=caption)
            elif pmedia == "audio":
                await application.bot.send_audio(chat_id=user.id, audio=pfile, caption=caption)
            elif pmedia == "voice":
                await application.bot.send_voice(chat_id=user.id, voice=pfile, caption=caption)
            else:
                await application.bot.send_message(chat_id=user.id, text=caption)
            await query.message.reply_text("🔗 Sent to your private chat — forward it to others from there.")
        except Exception as e:
            await query.message.reply_text(f"Share failed: {e}")

# ---------- comment saving handler (when user sends text while commenting) ----------
async def save_comment_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if "commenting_post" not in context.user_data:
        return
    post_id = context.user_data.pop("commenting_post")
    comment_text = (update.message.text or "").strip()
    if not comment_text:
        await update.message.reply_text("Empty comment ignored.")
        return
    cid = add_comment(post_id, update.effective_user.id, comment_text)
    await update.message.reply_text("✅ Comment added!")

# ---------- Admin commands ----------
async def admin_ui_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid not in ADMIN_USER_IDS:
        await update.message.reply_text("Admin tools are restricted.")
        return
    await update.message.reply_text("Admin commands: /admin_stats /admin_users /admin_posts")

async def admin_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid not in ADMIN_USER_IDS:
        await update.message.reply_text("Restricted.")
        return
    conn = db_conn(); c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM users"); users_count = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM posts"); posts_count = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM likes"); likes_count = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM comments"); comments_count = c.fetchone()[0]
    conn.close()
    await update.message.reply_text(f"Users: {users_count}\nPosts: {posts_count}\nLikes: {likes_count}\nComments: {comments_count}")

async def admin_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid not in ADMIN_USER_IDS:
        await update.message.reply_text("Restricted.")
        return
    conn = db_conn(); c = conn.cursor()
    c.execute("SELECT id, username, first_name FROM users ORDER BY joined_at DESC LIMIT 200")
    rows = c.fetchall(); conn.close()
    out = ["Recent users:"]
    for r in rows:
        out.append(f"{r[0]} - @{r[1] or r[2]}")
    await update.message.reply_text("\n".join(out))

async def admin_posts(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid not in ADMIN_USER_IDS:
        await update.message.reply_text("Restricted.")
        return
    rows = get_recent_posts(limit=50)
    out = []
    for pid, uid, uname, fname, text, mtype, fid, created in rows:
        out.append(f"Post {pid} by @{uname or fname} - {mtype or 'text'} - {created}")
    await update.message.reply_text("\n".join(out) or "No posts.")

# ---------- who follows and following lists ----------
async def cmd_followers(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    rows = get_followers(uid)
    if not rows:
        await update.message.reply_text("No followers yet.")
        return
    lines = [f"Followers ({len(rows)}):"]
    for r in rows:
        lines.append(f"- @{r[1] or r[2]}")
    await update.message.reply_text("\n".join(lines))

async def cmd_following(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    rows = get_following(uid)
    if not rows:
        await update.message.reply_text("Not following anyone.")
        return
    lines = [f"Following ({len(rows)}):"]
    for r in rows:
        lines.append(f"- @{r[1] or r[2]}")
    await update.message.reply_text("\n".join(lines))

# ---------- follow/unfollow via command (alternative) ----------
async def cmd_follow(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /follow @username")
        return
    target = context.args[0].strip().lstrip("@")
    trow = get_user_row_by_username(target)
    if not trow: await update.message.reply_text("User not found."); return
    target_id = trow[0]
    ok = follow_user(update.effective_user.id, target_id)
    if ok: await update.message.reply_text("✅ Now following.") 
    else: await update.message.reply_text("Already following or error.")

async def cmd_unfollow(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /unfollow @username")
        return
    target = context.args[0].strip().lstrip("@")
    trow = get_user_row_by_username(target)
    if not trow: await update.message.reply_text("User not found."); return
    target_id = trow[0]
    unfollow_user(update.effective_user.id, target_id)
    await update.message.reply_text("✅ Unfollowed.")

# ---------- message handler fallback for commands we used (explore) ----------
async def generic_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # handle explore flow separately
    if context.user_data.get("awaiting_explore"):
        await explore_handler(update, context); return
    # handle comment save
    if context.user_data.get("commenting_post"):
        await save_comment_text(update, context); return
    # otherwise generic incoming
    await incoming_message(update, context)

# ---------- Main ----------
if __name__ == "__main__":
    init_db()
    application = ApplicationBuilder().token(BOT_TOKEN).build()

    # Commands
    application.add_handler(CommandHandler("start", start_cmd))
    application.add_handler(CommandHandler("search", cmd_search))
    application.add_handler(CommandHandler("view", cmd_view))
    application.add_handler(CommandHandler("followers", cmd_followers))
    application.add_handler(CommandHandler("following", cmd_following))
    application.add_handler(CommandHandler("follow", cmd_follow))
    application.add_handler(CommandHandler("unfollow", cmd_unfollow))

    # Admin
    application.add_handler(CommandHandler("admin_stats", admin_stats))
    application.add_handler(CommandHandler("admin_users", admin_users))
    application.add_handler(CommandHandler("admin_posts", admin_posts))
    # Message and media handling
    application.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, generic_message_handler))
    # Post action callbacks
    application.add_handler(CallbackQueryHandler(callback_handler))

    print("🤖 TeleSocial v6 running...")
    application.run_polling()
