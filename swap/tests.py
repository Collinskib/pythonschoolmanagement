from django.test import TestCase
from swap.models import SwapperUser, SwapRequest, SwapMessage, ReportedMessage


class SwapperUserModelTests(TestCase):
    """Tests for SwapperUser model methods."""

    def test_set_and_check_password(self):
        user = SwapperUser(full_name="Test Teacher", email="test@example.com")
        user.set_password("secure123")
        user.save()

        self.assertTrue(user.check_password("secure123"))
        self.assertFalse(user.check_password("wrongpassword"))

    def test_password_is_hashed(self):
        user = SwapperUser(full_name="Hash Test", email="hash@example.com")
        user.set_password("mypassword")
        # The raw_password field should not store the plain text
        self.assertNotEqual(user.raw_password, "mypassword")
        self.assertTrue(user.raw_password.startswith("pbkdf2_sha256$") or
                        user.raw_password.startswith("md5$") or
                        user.raw_password.startswith("argon2"))

    def test_clean_strips_name(self):
        user = SwapperUser(full_name="  John Doe  ", email="  JOHN@Example.COM  ")
        user.clean()
        self.assertEqual(user.full_name, "John Doe")
        self.assertEqual(user.email, "john@example.com")

    def test_str_representation(self):
        user = SwapperUser(full_name="Test", email="test@school.com")
        self.assertEqual(str(user), "SwapperUser(test@school.com)")

    def test_school_level_choices(self):
        user = SwapperUser.objects.create(
            full_name="Primary Teacher",
            email="primary@test.com",
            raw_password="hashed",
            school_level=SwapperUser.SchoolLevel.PRIMARY
        )
        self.assertEqual(user.school_level, "PRIMARY")

        user2 = SwapperUser.objects.create(
            full_name="Senior Teacher",
            email="senior@test.com",
            raw_password="hashed",
            school_level=SwapperUser.SchoolLevel.SENIOR
        )
        self.assertEqual(user2.school_level, "SENIOR")


class SwapRequestModelTests(TestCase):
    """Tests for SwapRequest model."""

    def setUp(self):
        self.user = SwapperUser.objects.create(
            full_name="Swap Teacher",
            email="swap@test.com",
            raw_password="hashed",
            current_county="Nairobi",
            preferred_county="Mombasa"
        )

    def test_create_swap_request(self):
        request = SwapRequest.objects.create(
            swapper=self.user,
            current_county="Nairobi",
            current_sub_county="Westlands",
            preferred_county="Mombasa",
            preferred_sub_county="Nyali",
            subjects="Mathematics, Physics"
        )
        self.assertIn("Nairobi", str(request))
        self.assertIn("Mombasa", str(request))

    def test_swap_request_likes(self):
        request = SwapRequest.objects.create(
            swapper=self.user,
            current_county="Nairobi",
            current_sub_county="Westlands",
            preferred_county="Kisumu",
            preferred_sub_county="Central"
        )
        other_user = SwapperUser.objects.create(
            full_name="Other Teacher",
            email="other@test.com",
            raw_password="hashed"
        )
        request.likes.add(other_user)
        self.assertEqual(request.likes.count(), 1)
        self.assertIn(other_user, request.likes.all())


class SwapMessageModelTests(TestCase):
    """Tests for SwapMessage model."""

    def setUp(self):
        self.sender = SwapperUser.objects.create(
            full_name="Sender", email="sender@test.com", raw_password="hashed"
        )
        self.recipient = SwapperUser.objects.create(
            full_name="Recipient", email="recipient@test.com", raw_password="hashed"
        )

    def test_create_message(self):
        msg = SwapMessage.objects.create(
            sender=self.sender,
            recipient=self.recipient,
            body="Hello, interested in swapping?"
        )
        self.assertFalse(msg.read)
        self.assertIn("->", str(msg))

    def test_mark_as_read(self):
        msg = SwapMessage.objects.create(
            sender=self.sender,
            recipient=self.recipient,
            body="Test message"
        )
        msg.read = True
        msg.save()
        msg.refresh_from_db()
        self.assertTrue(msg.read)


class ReportedMessageModelTests(TestCase):
    """Tests for ReportedMessage model."""

    def setUp(self):
        self.sender = SwapperUser.objects.create(
            full_name="Bad Actor", email="bad@test.com", raw_password="hashed"
        )
        self.reporter = SwapperUser.objects.create(
            full_name="Reporter", email="reporter@test.com", raw_password="hashed"
        )
        self.message = SwapMessage.objects.create(
            sender=self.sender,
            recipient=self.reporter,
            body="Suspicious content"
        )

    def test_create_report(self):
        report = ReportedMessage.objects.create(
            message=self.message,
            reporter=self.reporter,
            reason="This looks like a scam"
        )
        self.assertIn("reported", str(report).lower())
        self.assertEqual(report.reason, "This looks like a scam")


class SwapperUserBlockTests(TestCase):
    """Tests for SwapperUser blocking functionality."""

    def setUp(self):
        self.user1 = SwapperUser.objects.create(
            full_name="User One", email="user1@test.com", raw_password="hashed"
        )
        self.user2 = SwapperUser.objects.create(
            full_name="User Two", email="user2@test.com", raw_password="hashed"
        )

    def test_block_user(self):
        self.user1.blocked_users.add(self.user2)
        self.assertIn(self.user2, self.user1.blocked_users.all())
        # Blocking is not symmetric
        self.assertNotIn(self.user1, self.user2.blocked_users.all())

    def test_pin_user(self):
        self.user1.pinned_peers.add(self.user2)
        self.assertIn(self.user2, self.user1.pinned_peers.all())
