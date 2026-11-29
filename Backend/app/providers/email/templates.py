"""EVSU-OC branded email templates for OTP, Password Reset, and Maintenance Invitations."""

import html
from app.providers.email.base import EmailMessage


def _wrap_html(title: str, body_html: str) -> str:
    return f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:24px;background:#F4F5F7;font-family:'Plus Jakarta Sans',Arial,sans-serif;color:#111827;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:560px;margin:0 auto;background:#FFFFFF;border-radius:16px;overflow:hidden;border:1px solid #E2E8F0;">
    <tr>
      <td style="background:linear-gradient(135deg,#7A1228 0%,#9E3D1A 100%);padding:22px 28px;color:#FFFFFF;">
        <div style="font-size:18px;font-weight:800;letter-spacing:-0.02em;">CampusCare &middot; EVSU-OC</div>
        <div style="font-size:12px;opacity:0.88;margin-top:4px;">{html.escape(title)}</div>
      </td>
    </tr>
    <tr>
      <td style="padding:28px;font-size:14px;line-height:1.6;color:#334155;">
        {body_html}
      </td>
    </tr>
    <tr>
      <td style="padding:16px 28px;background:#F8FAFC;border-top:1px solid #E2E8F0;font-size:12px;color:#64748B;">
        This is an automated message from CampusCare (EVSU Ormoc Campus). Do not share verification codes or reset links with anyone.
      </td>
    </tr>
  </table>
</body>
</html>"""


def build_registration_otp_email(
    *,
    to_email: str,
    first_name: str,
    otp_code: str,
    expiry_minutes: int,
) -> EmailMessage:
    safe_name = html.escape(first_name)
    safe_otp = html.escape(otp_code)
    body = f"""
      <p style="margin-top:0;">Hi <strong>{safe_name}</strong>,</p>
      <p>Use the 6-digit verification code below to finish creating your CampusCare account:</p>
      <div style="margin:22px 0;text-align:center;">
        <span style="display:inline-block;padding:14px 28px;background:#FBF0F2;border:2px dashed #7A1228;border-radius:12px;font-size:28px;font-weight:800;letter-spacing:8px;color:#7A1228;">
          {safe_otp}
        </span>
      </div>
      <p style="margin-bottom:0;">This code expires in <strong>{expiry_minutes} minutes</strong>. If you did not request this account, you can safely ignore this email.</p>
    """
    text = (
        f"Hi {first_name},\n\n"
        f"Your CampusCare verification code is: {otp_code}\n"
        f"This code expires in {expiry_minutes} minutes.\n"
    )
    return EmailMessage(
        to_email=to_email,
        subject=f"[CampusCare] Your Verification Code: {otp_code}",
        html_body=_wrap_html("Account Verification", body),
        text_body=text,
    )


def build_password_reset_email(
    *,
    to_email: str,
    first_name: str,
    reset_link: str,
    expiry_minutes: int,
    portal_label: str,
) -> EmailMessage:
    safe_name = html.escape(first_name)
    safe_link = html.escape(reset_link, quote=True)
    safe_portal = html.escape(portal_label)
    body = f"""
      <p style="margin-top:0;">Hi <strong>{safe_name}</strong>,</p>
      <p>We received a request to reset or change the password for your <strong>{safe_portal}</strong> account.</p>
      <div style="margin:24px 0;text-align:center;">
        <a href="{safe_link}" style="display:inline-block;padding:13px 26px;background:#7A1228;color:#FFFFFF;text-decoration:none;font-weight:700;border-radius:10px;">
          Reset Password
        </a>
      </div>
      <p style="font-size:12.5px;color:#64748B;">Or copy and paste this link into your browser:<br>
      <span style="word-break:break-all;color:#7A1228;">{safe_link}</span></p>
      <p style="margin-bottom:0;">This single-use link expires in <strong>{expiry_minutes} minutes</strong>.</p>
    """
    text = (
        f"Hi {first_name},\n\n"
        f"Reset your CampusCare ({portal_label}) password using this single-use link "
        f"(expires in {expiry_minutes} minutes):\n{reset_link}\n"
    )
    return EmailMessage(
        to_email=to_email,
        subject="[CampusCare] Password Reset Link",
        html_body=_wrap_html("Password Reset Request", body),
        text_body=text,
    )


def build_maintenance_invite_email(
    *,
    to_email: str,
    invite_link: str,
    categories: list[str],
    expiry_hours: int,
) -> EmailMessage:
    safe_link = html.escape(invite_link, quote=True)
    cat_badges = ", ".join(html.escape(c) for c in categories)
    body = f"""
      <p style="margin-top:0;">Hello,</p>
      <p>You have been invited by the CampusCare Administrator to join the <strong>EVSU-OC Maintenance Personnel</strong> portal.</p>
      <p><strong>Assigned Specialization(s):</strong> {cat_badges}</p>
      <div style="margin:24px 0;text-align:center;">
        <a href="{safe_link}" style="display:inline-block;padding:13px 26px;background:#1E6B37;color:#FFFFFF;text-decoration:none;font-weight:700;border-radius:10px;">
          Activate Account &amp; Set Password
        </a>
      </div>
      <p style="font-size:12.5px;color:#64748B;">Or copy and paste this link:<br>
      <span style="word-break:break-all;color:#1E6B37;">{safe_link}</span></p>
      <p style="margin-bottom:0;">This invitation expires in <strong>{expiry_hours} hours</strong>.</p>
    """
    text = (
        "You have been invited to join the CampusCare EVSU-OC Maintenance Portal.\n"
        f"Assigned Specialization(s): {', '.join(categories)}\n\n"
        f"Activate your account here (expires in {expiry_hours} hours):\n{invite_link}\n"
    )
    return EmailMessage(
        to_email=to_email,
        subject="[CampusCare] Maintenance Personnel Account Invitation",
        html_body=_wrap_html("Maintenance Staff Invitation", body),
        text_body=text,
    )


def build_ticket_alert_email(
    *,
    to_email: str,
    first_name: str,
    ticket_code: str,
    category_name: str,
    asset: str,
    building: str,
    room: str,
    description: str,
    portal_url: str,
    fallback_reason: str,
    is_reopened: bool = False,
) -> EmailMessage:
    safe_name = html.escape(first_name)
    safe_code = html.escape(ticket_code)
    safe_cat = html.escape(category_name)
    safe_asset = html.escape(asset)
    safe_building = html.escape(building)
    safe_room = html.escape(room)
    safe_desc = html.escape(description)
    safe_portal = html.escape(portal_url, quote=True)

    reason_note = (
        "Automatic Gmail failover: SMS delivery to your mobile number failed, so we sent this alert by email."
        if fallback_reason == "sms_failed"
        else "Email delivery: No mobile number is configured on your Maintenance account."
    )
    prefix = "Reopened " if is_reopened else "New "

    body = f"""
      <p style="margin-top:0;">Hi <strong>{safe_name}</strong>,</p>
      <p>A <strong>{prefix}{safe_cat}</strong> maintenance ticket requires attention from your team:</p>
      <table role="presentation" width="100%" cellspacing="0" cellpadding="8" style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:10px;font-size:13.5px;margin:16px 0;">
        <tr><td width="130" style="color:#64748B;font-weight:600;">Ticket Code</td><td style="font-weight:700;color:#7A1228;">{safe_code}</td></tr>
        <tr><td style="color:#64748B;font-weight:600;">Category</td><td>{safe_cat}</td></tr>
        <tr><td style="color:#64748B;font-weight:600;">Asset</td><td>{safe_asset}</td></tr>
        <tr><td style="color:#64748B;font-weight:600;">Location</td><td>{safe_building} &mdash; {safe_room}</td></tr>
        <tr><td style="color:#64748B;font-weight:600;vertical-align:top;">Description</td><td>{safe_desc}</td></tr>
      </table>
      <div style="margin:22px 0;text-align:center;">
        <a href="{safe_portal}" style="display:inline-block;padding:12px 24px;background:#1E6B37;color:#FFFFFF;text-decoration:none;font-weight:700;border-radius:10px;">
          Open Maintenance Portal
        </a>
      </div>
      <p style="margin-bottom:0;font-size:12px;color:#475569;background:#EFF6FF;border:1px solid #BFDBFE;padding:10px 12px;border-radius:8px;">
        {html.escape(reason_note)}
      </p>
    """
    text = (
        f"Hi {first_name},\n\n"
        f"{prefix}{category_name} Ticket Alert: {ticket_code}\n"
        f"Asset: {asset}\n"
        f"Location: {building} - {room}\n"
        f"Description: {description}\n\n"
        f"Open Maintenance Portal: {portal_url}\n\n"
        f"({reason_note})\n"
    )
    return EmailMessage(
        to_email=to_email,
        subject=f"[CampusCare] {prefix}{category_name} Ticket {ticket_code} ({building} - {room})",
        html_body=_wrap_html("Maintenance Ticket Alert", body),
        text_body=text,
    )


def build_office_invite_email(
    *,
    to_email: str,
    role_label: str,
    invite_link: str,
    expiry_hours: int,
    accent_hex: str = "#0F4C81",
) -> EmailMessage:
    safe_link = html.escape(invite_link, quote=True)
    safe_role = html.escape(role_label)
    safe_color = html.escape(accent_hex)
    body = f"""
      <p style="margin-top:0;">Hello,</p>
      <p>You have been invited by the CampusCare Administrator to join the <strong>EVSU-OC {safe_role}</strong> portal.</p>
      <div style="margin:24px 0;text-align:center;">
        <a href="{safe_link}" style="display:inline-block;padding:13px 26px;background:{safe_color};color:#FFFFFF;text-decoration:none;font-weight:700;border-radius:10px;">
          Activate Account &amp; Set Password
        </a>
      </div>
      <p style="font-size:12.5px;color:#64748B;">Or copy and paste this link:<br>
      <span style="word-break:break-all;color:{safe_color};">{safe_link}</span></p>
      <p style="margin-bottom:0;">This invitation expires in <strong>{expiry_hours} hours</strong>.</p>
    """
    text = (
        f"You have been invited to join the CampusCare EVSU-OC {role_label} Portal.\n\n"
        f"Activate your account here (expires in {expiry_hours} hours):\n{invite_link}\n"
    )
    return EmailMessage(
        to_email=to_email,
        subject=f"[CampusCare] {role_label} Account Invitation",
        html_body=_wrap_html(f"{role_label} Invitation", body),
        text_body=text,
    )


def build_procurement_alert_email(
    *,
    to_email: str,
    first_name: str,
    subject_title: str,
    intro_text: str,
    details: list[tuple[str, str]],
    portal_url: str,
    button_label: str,
    accent_hex: str = "#0F4C81",
) -> EmailMessage:
    safe_name = html.escape(first_name)
    safe_title = html.escape(subject_title)
    safe_intro = html.escape(intro_text)
    safe_url = html.escape(portal_url, quote=True)
    safe_btn = html.escape(button_label)
    safe_color = html.escape(accent_hex)

    rows_html = "".join(
        f'<tr><td width="140" style="color:#64748B;font-weight:600;">{html.escape(k)}</td>'
        f'<td>{html.escape(v)}</td></tr>'
        for k, v in details
    )
    rows_text = "\n".join(f"{k}: {v}" for k, v in details)
    body = f"""
      <p style="margin-top:0;">Hi <strong>{safe_name}</strong>,</p>
      <p>{safe_intro}</p>
      <table role="presentation" width="100%" cellspacing="0" cellpadding="8" style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:10px;font-size:13.5px;margin:16px 0;">
        {rows_html}
      </table>
      <div style="margin:22px 0;text-align:center;">
        <a href="{safe_url}" style="display:inline-block;padding:12px 24px;background:{safe_color};color:#FFFFFF;text-decoration:none;font-weight:700;border-radius:10px;">
          {safe_btn}
        </a>
      </div>
    """
    text = f"Hi {first_name},\n\n{intro_text}\n\n{rows_text}\n\nOpen Portal: {portal_url}\n"
    return EmailMessage(
        to_email=to_email,
        subject=f"[CampusCare] {subject_title}",
        html_body=_wrap_html(safe_title, body),
        text_body=text,
    )

