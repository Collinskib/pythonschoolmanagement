import datetime
from django.core.management.base import BaseCommand
from django.core.mail import EmailMultiAlternatives
from django.utils import timezone
from django.conf import settings
from portal.models import School

class Command(BaseCommand):
    help = 'Sends professional subscription expiry notifications to schools'

    def handle(self, *args, **options):
        today = timezone.now().date()
        
        # 1. Targeted Notification Windows
        notifications = [
            {'days': 7, 'subject': 'Your Mwalimu Ease Pro subscription is expiring soon'},
            {'days': 1, 'subject': 'Action Required: Your Mwalimu Ease Pro subscription expires tomorrow'},
            {'days': 0, 'subject': 'Final Notice: Your Mwalimu Ease Pro subscription expires today'},
            {'days': -1, 'subject': 'Important: Your Mwalimu Ease Pro subscription has expired'}
        ]

        for note in notifications:
            target_date = today + datetime.timedelta(days=note['days'])
            schools = School.objects.filter(pro_expiry_date=target_date, is_paid=(note['days'] >= 0))
            
            for school in schools:
                self.send_professional_email(school, note['subject'], note['days'])

    def send_professional_email(self, school, subject, days_remaining):
        # We prefer sending to recovery_email if it exists, fallback to school name as identifier
        recipient = school.recovery_email
        if not recipient:
            self.stdout.write(self.style.WARNING(f"Skipping {school.name}: No recovery_email found."))
            return

        # Spam-safe practices:
        # - Plain text version included
        # - Clean branding, no excessive links
        # - Physical address included (Can-Spam compliance)
        
        if days_remaining > 0:
            status_msg = f"expires in {days_remaining} days" if days_remaining > 1 else "expires tomorrow"
        elif days_remaining == 0:
            status_msg = "expires today"
        else:
            status_msg = "has expired"

        text_content = (
            f"Hello {school.name},\n\n"
            f"We are writing to remind you that your Mwalimu Ease Pro subscription {status_msg} on {school.pro_expiry_date}.\n\n"
            f"To ensure your school continues to enjoy seamless access to official reporting, finance management, "
            f"and our full suite of premium tools, please consider renewing your subscription.\n\n"
            f"You can initiate a renewal request directly from your dashboard or by replying to this email.\n\n"
            f"We value your commitment to excellence in school management.\n\n"
            f"Best regards,\n"
            f"Mwalimu Ease Support Team\n"
            f"www.mwalimuease.com\n\n"
            f"Mwalimu Ease, Nairobi, Kenya"
        )

        html_content = f"""
        <div style="font-family: sans-serif; max-width: 600px; margin: auto; color: #334155; line-height: 1.6;">
            <div style="background: #4f46e5; padding: 20px; text-align: center; border-radius: 10px 10px 0 0;">
                <h1 style="color: white; margin: 0; font-size: 24px;">Mwalimu Ease</h1>
            </div>
            <div style="padding: 30px; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 0 0 10px 10px;">
                <h2 style="color: #0f172a; margin-top: 0;">Subscription Reminder</h2>
                <p>Hello <strong>{school.name}</strong>,</p>
                <p>We are writing to remind you that your Mwalimu Ease Pro subscription <strong>{status_msg}</strong> on <strong>{school.pro_expiry_date}</strong>.</p>
                <p>To ensure your school continues to enjoy seamless access to official reporting and premium tools, please renew your subscription soon.</p>
                <div style="text-align: center; margin: 30px 0;">
                    <a href="https://mwalimuease.com/upgrade/" style="background: #4f46e5; color: white; padding: 15px 25px; text-decoration: none; border-radius: 8px; font-weight: bold;">Renew Now</a>
                </div>
                <p>We value your commitment to excellence in school management. If you have any questions, simply reply to this email.</p>
                <p>Best regards,<br><strong>Mwalimu Ease Support Team</strong></p>
            </div>
            <div style="text-align: center; padding: 20px; font-size: 12px; color: #94a3b8;">
                <p>Mwalimu Ease, Nairobi, Kenya</p>
                <p>You are receiving this because you are an administrative contact for {school.name}.</p>
            </div>
        </div>
        """

        msg = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[recipient],
            # To avoid spam filters, we don't use 'reply_to' if it's the same as from_email
            # and we ensure the 'From' name is professional.
        )
        msg.attach_alternative(html_content, "text/html")
        
        try:
            msg.send()
            self.stdout.write(self.style.SUCCESS(f"Notification sent to {school.name} ({recipient})"))
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Failed to send to {school.name}: {e}"))
