import os
import re
import requests
import logging
from telegram import Update, InputMediaVideo, InputMediaPhoto
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from telegram.error import TelegramError
import instaloader
import tempfile

# تنظیمات از متغیرهای محیطی
BOT_TOKEN = os.environ.get('BOT_TOKEN', 'YOUR_BOT_TOKEN')

# دیکشنری mapping کاربران به کانال‌هایشان
# فرمت: USER_ID: CHANNEL_ID
USER_CHANNEL_MAPPING = {
    int(os.environ.get('USER_A_ID', '123456789')): int(os.environ.get('CHANNEL_A_ID', '-1001111111111')),
    int(os.environ.get('USER_B_ID', '987654321')): int(os.environ.get('CHANNEL_B_ID', '-1002222222222')),
    int(os.environ.get('USER_C_ID', '555555555')): int(os.environ.get('CHANNEL_C_ID', '-1003333333333')),
}

# تنظیمات لاگ
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# مدیریت خطا
def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    logger.error(msg="خطا در بات:", exc_info=context.error)

# بررسی کاربر مجاز و دریافت آی‌دی کانال مربوطه
def get_user_channel(user_id):
    return USER_CHANNEL_MAPPING.get(user_id)

# پاکسازی کپشن
def clean_caption(caption):
    if not caption:
        return ""
    
    # حذف لینک‌ها
    caption = re.sub(r'http\S+', '', caption)
    # حذف هشتگ‌ها
    caption = re.sub(r'#\w+', '', caption)
    # حذف mentions
    caption = re.sub(r'@\w+', '', caption)
    
    return caption.strip()

# دریافت اطلاعات پست اینستاگرام
def get_instagram_post_info(url):
    try:
        L = instaloader.Instaloader(
            download_pictures=False,
            download_videos=False,
            download_video_thumbnails=False,
            download_geotags=False,
            download_comments=False,
            save_metadata=False,
            compress_json=False
        )
        
        # استخراج shortcode از URL
        if "/p/" in url:
            shortcode = url.split("/p/")[1].split("/")[0]
        elif "/reel/" in url:
            shortcode = url.split("/reel/")[1].split("/")[0]
        else:
            return None, "لینک نامعتبر است"
        
        post = instaloader.Post.from_shortcode(L.context, shortcode)
        
        # بررسی نوع محتوا
        media_info = {
            'is_video': post.is_video,
            'mediacount': post.mediacount,
            'caption': clean_caption(post.caption),
            'shortcode': shortcode,
            'urls': []
        }
        
        # اگر ویدیو است
        if post.is_video:
            if post.video_url:
                media_info['urls'].append({
                    'url': post.video_url,
                    'type': 'video'
                })
        
        # اگر پست چندرسانه‌ای است
        elif post.mediacount > 1:
            for node in post.get_sidecar_nodes():
                if node.is_video:
                    if node.video_url:
                        media_info['urls'].append({
                            'url': node.video_url,
                            'type': 'video'
                        })
                else:
                    if node.display_url:
                        media_info['urls'].append({
                            'url': node.display_url,
                            'type': 'photo'
                        })
        
        # اگر عکس است
        else:
            if post.url:
                media_info['urls'].append({
                    'url': post.url,
                    'type': 'photo'
                })
        
        return media_info, None
        
    except Exception as e:
        logger.error(f"Error getting Instagram info: {e}")
        return None, f"خطا در دریافت اطلاعات: {str(e)}"

# دانلود و ارسال مستقیم به کانال کاربر
async def download_and_send_to_user_channel(update: Update, context: ContextTypes.DEFAULT_TYPE, media_info, channel_id):
    caption = media_info['caption']
    user_id = update.effective_user.id
    
    try:
        # اگر محتوای تکی است
        if len(media_info['urls']) == 1:
            media_url = media_info['urls'][0]['url']
            media_type = media_info['urls'][0]['type']
            
            if media_type == 'video':
                message = await update.message.reply_text("🎬 در حال دانلود ویدیو...")
                
                # دانلود موقت ویدیو
                temp_file = tempfile.NamedTemporaryFile(delete=False, suffix='.mp4')
                try:
                    response = requests.get(media_url, stream=True, timeout=30)
                    for chunk in response.iter_content(chunk_size=8192):
                        temp_file.write(chunk)
                    temp_file.close()
                    
                    # ارسال مستقیم به کانال کاربر
                    with open(temp_file.name, 'rb') as video_file:
                        await context.bot.send_video(
                            chat_id=channel_id,
                            video=video_file,
                            caption=caption[:1024] if caption else None,
                            supports_streaming=True
                        )
                    
                    await message.edit_text("✅ محتوای مدنظر شما دریافت شد. برای مشاهده آن، به کانال مربوطه مراجعه کنید")
                    
                except Exception as e:
                    await message.edit_text("❌ خطا در دانلود ویدیو")
                    logger.error(f"Video download error: {e}")
                finally:
                    if os.path.exists(temp_file.name):
                        os.unlink(temp_file.name)
            
            else:  # عکس
                message = await update.message.reply_text("🖼️ در حال دانلود عکس...")
                
                try:
                    # ارسال مستقیم به کانال کاربر
                    await context.bot.send_photo(
                        chat_id=channel_id,
                        photo=media_url,
                        caption=caption[:1024] if caption else None
                    )
                    
                    await message.edit_text("✅ محتوای مدنظر شما دریافت شد. برای مشاهده آن، به کانال مربوطه مراجعه کنید")
                except Exception as e:
                    await message.edit_text("❌ خطا در ارسال عکس")
                    logger.error(f"Photo send error: {e}")
        
        # اگر آلبوم است
        else:
            message = await update.message.reply_text(f"📚 در حال دانلود آلبوم ({len(media_info['urls'])} مدیا)...")
            
            media_group = []
            temp_files = []
            
            try:
                for i, media_item in enumerate(media_info['urls']):
                    if media_item['type'] == 'video':
                        # دانلود ویدیو
                        temp_file = tempfile.NamedTemporaryFile(delete=False, suffix='.mp4')
                        response = requests.get(media_item['url'], stream=True, timeout=30)
                        for chunk in response.iter_content(chunk_size=8192):
                            temp_file.write(chunk)
                        temp_file.close()
                        temp_files.append(temp_file.name)
                        
                        media = InputMediaVideo(
                            media=open(temp_file.name, 'rb'),
                            caption=caption[:1024] if caption and i == 0 else None
                        )
                    
                    else:  # عکس
                        media = InputMediaPhoto(
                            media=media_item['url'],
                            caption=caption[:1024] if caption and i == 0 else None
                        )
                    
                    media_group.append(media)
                
                # ارسال آلبوم به کانال کاربر
                await context.bot.send_media_group(
                    chat_id=channel_id,
                    media=media_group
                )
                
                await message.edit_text("✅ محتوای مدنظر شما دریافت شد. برای مشاهده آن، به کانال مربوطه مراجعه کنید")
                
            except Exception as e:
                await message.edit_text("❌ خطا در پردازش آلبوم")
                logger.error(f"Album error: {e}")
            finally:
                # پاکسازی فایل‌های موقت
                for temp_file in temp_files:
                    if os.path.exists(temp_file):
                        os.unlink(temp_file)
    
    except TelegramError as e:
        logger.error(f"Telegram error for user {user_id}: {e}")
        await update.message.reply_text("❌ خطا در ارسال محتوا به کانال")
    except Exception as e:
        logger.error(f"Unexpected error for user {user_id}: {e}")
        await update.message.reply_text("❌ خطای غیرمنتظره در پردازش محتوا")

# هندلر شروع
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    channel_id = get_user_channel(user_id)
    
    if not channel_id:
        await update.message.reply_text("❌ شما دسترسی به این بات را ندارید.")
        return
    
    await update.message.reply_text(
        f"👋 سلام کاربر {user_id}!\n"
        "لینک پست اینستاگرام را برای من بفرستید.\n\n"
        "📹 پست‌های ویدیویی و تصویری پشتیبانی می‌شوند\n"
        "📚 آلبوم‌های چندرسانه‌ای نیز قابل دریافت هستند\n"
        "🚫 استوری و هایلایت پشتیبانی نمی‌شوند\n\n"
        f"📢 محتواها به کانال اختصاصی شما ارسال خواهند شد"
    )

# هندلر دریافت لینک
async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    channel_id = get_user_channel(user_id)
    
    if not channel_id:
        await update.message.reply_text("❌ شما دسترسی به این بات را ندارید.")
        return
    
    message_text = update.message.text.strip()
    
    # بررسی لینک اینستاگرام
    if 'instagram.com' in message_text:
        if '/stories/' in message_text or '/reel/' in message_text:
            await update.message.reply_text("❌ فقط میتونم پست‌های اینستاگرامو برات دانلود کنم😊")
            return
        
        await update.message.reply_text("🔍 در حال بررسی لینک...")
        
        media_info, error = get_instagram_post_info(message_text)
        
        if error:
            await update.message.reply_text(f"❌ {error}")
            return
        
        if not media_info['urls']:
            await update.message.reply_text("❌ محتوایی برای دانلود یافت نشد")
            return
        
        await download_and_send_to_user_channel(update, context, media_info, channel_id)
    
    else:
        await update.message.reply_text(
            "❌ لینکی که فرستادی، مربوط به اینستاگرام نیست.\n"
            "📍 اینجا فقط مربوط به دانلود پست‌های اینستاگرامه. لینک درست ارسال کن."
        )

# تابع اصلی
def main():
    # ایجاد اپلیکیشن
    application = Application.builder().token(BOT_TOKEN).build()
    
    # اضافه کردن هندلرها
    application.add_handler(CommandHandler("start", start))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    
    # مدیریت خطا
    application.add_error_handler(error_handler)
    
    # لاگ اطلاعات کاربران و کانال‌ها
    logger.info(f"🤖 بات برای {len(USER_CHANNEL_MAPPING)} کاربر تنظیم شده است")
    for user_id, channel_id in USER_CHANNEL_MAPPING.items():
        logger.info(f"👤 کاربر {user_id} → 📢 کانال {channel_id}")
    
    # شروع بات
    logger.info("🤖 بات در حال اجراست...")
    print("🤖 بات در حال اجراست...")
    application.run_polling()

if __name__ == "__main__":
    main()