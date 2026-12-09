import smtplib
import unittest
from unittest.mock import MagicMock, patch

import mongoengine as me
import mongomock

from bussaya import models
from bussaya.utils.mailer import Mailer


class MailerTest(unittest.TestCase):
    def test_disabled_mailer_does_not_send(self):
        with patch.object(smtplib, "SMTP") as smtp:
            sent, error = Mailer({"MAIL_ENABLED": False}).send("a@x.com", "s", "b")

        self.assertFalse(sent)
        self.assertIn("disabled", error)
        smtp.assert_not_called()

    def test_connection_failure_is_returned_not_raised(self):
        with patch.object(
            smtplib, "SMTP", side_effect=ConnectionRefusedError("refused")
        ):
            sent, error = Mailer({"MAIL_ENABLED": True}).send("a@x.com", "s", "b")

        self.assertFalse(sent)
        self.assertIn("refused", error)

    def test_successful_send(self):
        server = MagicMock()
        with patch.object(smtplib, "SMTP", return_value=server):
            sent, error = Mailer(
                {"MAIL_ENABLED": True, "MAIL_SENDER": "bot@x.com"}
            ).send("a@x.com", "Subject", "Body")

        self.assertTrue(sent)
        self.assertIsNone(error)
        server.sendmail.assert_called_once()
        self.assertEqual(server.sendmail.call_args[0][1], ["a@x.com"])
        server.quit.assert_called_once()


class EmailTemplateSampleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        me.connect(
            "test_mailer",
            mongo_client_class=mongomock.MongoClient,
            alias="default",
        )

    @classmethod
    def tearDownClass(cls):
        me.disconnect(alias="default")

    def setUp(self):
        models.EmailTemplate.drop_collection()

    def test_every_default_template_renders_with_sample_values(self):
        for template_type, _ in models.EMAIL_TEMPLATE_TYPE:
            template = models.EmailTemplate.get_or_create_default(template_type)
            subject, body = template.render_sample()

            self.assertIn("Sample Class", subject + body, template_type)
            self.assertNotIn("{{", subject + body, template_type)

    def test_render_sample_overrides(self):
        template = models.EmailTemplate.get_or_create_default("meeting_reminder")
        _, body = template.render_sample(student_name="Somchai")

        self.assertIn("Dear Somchai", body)


if __name__ == "__main__":
    unittest.main()
