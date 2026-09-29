from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from datetime import timedelta

from portal.models import (
    School, GradeDefinition, StreamDefinition, Student, GradeCategory,
    TeacherProfile, Notification, User,
)
from elections.models import (
    Election, ElectionPosition, ElectionCandidate, VoterCode, Vote,
)


class BallotStationScopeTests(TestCase):
    """Regression: a station-scoped position (e.g. Class Representative) that has
    no shortlisted candidates in the voter's own polling station must not block
    ballot submission."""

    def setUp(self):
        self.school = School.objects.create(
            name="Election School", code="ELT01", approval_status='APPROVED',
        )
        self.cat = GradeCategory.objects.create(name="Junior", code="JNR")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Form 1", sequence=1, category=self.cat,
        )
        self.stream_a = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="East",
        )
        self.stream_b = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="West",
        )

        self.election = Election.objects.create(
            school=self.school, title="Prefect Elections",
            status=Election.Status.OPEN,
            voting_opens=timezone.now() - timedelta(hours=1),
            voting_closes=timezone.now() + timedelta(hours=1),
        )
        self.pos_captain = ElectionPosition.objects.create(
            school=self.school, election=self.election,
            name="School Captain", scope=ElectionPosition.Scope.SCHOOL, order=0,
        )
        self.pos_classrep = ElectionPosition.objects.create(
            school=self.school, election=self.election,
            name="Class Representative", scope=ElectionPosition.Scope.STATION, order=1,
        )

        captain = Student.objects.create(
            school=self.school, first_name="Cap", last_name="Tain",
            admission_number="S1", grade=self.grade, stream=self.stream_a,
        )
        rep_b = Student.objects.create(
            school=self.school, first_name="Rep", last_name="Bee",
            admission_number="S2", grade=self.grade, stream=self.stream_b,
        )
        ElectionCandidate.objects.create(
            school=self.school, election=self.election,
            position=self.pos_captain, student=captain,
            status=ElectionCandidate.Status.SHORTLISTED,
        )
        # Class rep only exists for stream B (West)
        ElectionCandidate.objects.create(
            school=self.school, election=self.election,
            position=self.pos_classrep, student=rep_b,
            status=ElectionCandidate.Status.SHORTLISTED,
        )

        # Voter in stream A — their station has NO class rep candidate
        self.voter_student = Student.objects.create(
            school=self.school, first_name="Vot", last_name="Er",
            admission_number="S3", grade=self.grade, stream=self.stream_a,
        )
        self.voter_code = VoterCode.objects.create(
            school=self.school, election=self.election,
            student=self.voter_student, code="VOTERABC",
        )

    def _login_voter(self):
        resp = self.client.post(
            reverse('elections:vote', args=[self.election.pk]), {'code': 'VOTERABC'}
        )
        self.assertEqual(resp.status_code, 302)

    def test_ballot_without_own_station_position_saves(self):
        self._login_voter()
        captain_cand = ElectionCandidate.objects.get(position=self.pos_captain)

        resp = self.client.post(
            reverse('elections:ballot', args=[self.election.pk]),
            {f'pos_{self.pos_captain.id}': str(captain_cand.pk)},
        )
        # Ballot accepted — no class rep choice demanded
        self.assertEqual(resp.status_code, 302)
        self.voter_code.refresh_from_db()
        self.assertTrue(self.voter_code.is_used)
        self.assertEqual(Vote.objects.filter(election=self.election).count(), 1)

    def test_own_station_position_still_required(self):
        # Give stream A its own class rep candidate — now a choice IS required
        rep_a = Student.objects.create(
            school=self.school, first_name="Rep", last_name="Aye",
            admission_number="S4", grade=self.grade, stream=self.stream_a,
        )
        rep_a_cand = ElectionCandidate.objects.create(
            school=self.school, election=self.election,
            position=self.pos_classrep, student=rep_a,
            status=ElectionCandidate.Status.SHORTLISTED,
        )
        self._login_voter()
        captain_cand = ElectionCandidate.objects.get(position=self.pos_captain)

        # Missing class-rep choice -> rejected, code still usable
        resp = self.client.post(
            reverse('elections:ballot', args=[self.election.pk]),
            {f'pos_{self.pos_captain.id}': str(captain_cand.pk)},
        )
        self.assertEqual(resp.status_code, 200)
        self.voter_code.refresh_from_db()
        self.assertFalse(self.voter_code.is_used)

        # Now vote properly incl. the station position
        resp = self.client.post(
            reverse('elections:ballot', args=[self.election.pk]),
            {
                f'pos_{self.pos_captain.id}': str(captain_cand.pk),
                f'pos_{self.pos_classrep.id}': str(rep_a_cand.pk),
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.voter_code.refresh_from_db()
        self.assertTrue(self.voter_code.is_used)
        self.assertEqual(Vote.objects.filter(election=self.election).count(), 2)

    def test_voter_cannot_pick_other_stations_candidate(self):
        # A second rep for stream A so the position is on this voter's ballot
        rep_a = Student.objects.create(
            school=self.school, first_name="Rep", last_name="Aye",
            admission_number="S4", grade=self.grade, stream=self.stream_a,
        )
        ElectionCandidate.objects.create(
            school=self.school, election=self.election,
            position=self.pos_classrep, student=rep_a,
            status=ElectionCandidate.Status.SHORTLISTED,
        )
        self._login_voter()
        captain_cand = ElectionCandidate.objects.get(position=self.pos_captain)
        rep_b_cand = ElectionCandidate.objects.get(
            position=self.pos_classrep, student__stream=self.stream_b
        )
        resp = self.client.post(
            reverse('elections:ballot', args=[self.election.pk]),
            {
                f'pos_{self.pos_captain.id}': str(captain_cand.pk),
                f'pos_{self.pos_classrep.id}': str(rep_b_cand.pk),  # wrong station
            },
        )
        self.assertEqual(resp.status_code, 200)  # rejected
        self.voter_code.refresh_from_db()
        self.assertFalse(self.voter_code.is_used)


class ElectionNotificationTests(TestCase):
    """Admins/officer notified on close; all staff on results declaration."""

    def setUp(self):
        from portal.models import User, AcademicTerm
        self.school = School.objects.create(
            name="El Notify", code="ELN01", approval_status='APPROVED',
        )
        self.admin = User.objects.create_user(
            username="admin@eln", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.t_user = User.objects.create_user(
            username="teacher@eln", password="password",
            role=User.Role.TEACHER, school=self.school,
        )
        self.teacher = TeacherProfile.objects.create(
            school=self.school, user=self.t_user,
            first_name="Off", last_name="Icer",
        )
        self.election = Election.objects.create(
            school=self.school, title="Prefect Poll",
            status=Election.Status.OPEN, returning_officer=self.teacher,
        )
        self.client.login(username="admin@eln", password="password")

    def test_close_notifies_admin_and_officer(self):
        # A second admin is notified; the acting admin is not self-notified.
        admin2 = User.objects.create_user(
            username="admin2@eln", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.client.post(
            reverse('elections:status', args=[self.election.pk]), {'action': 'close'}
        )
        self.assertTrue(
            Notification.objects.filter(recipient=admin2, title__icontains='closed').exists()
        )
        self.assertTrue(
            Notification.objects.filter(recipient=self.t_user, title__icontains='closed').exists()
        )
        self.assertFalse(
            Notification.objects.filter(recipient=self.admin).exists()
        )

    def test_declare_notifies_all_staff(self):
        admin2 = User.objects.create_user(
            username="admin2@eln", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.election.status = Election.Status.CLOSED
        self.election.save()
        self.client.post(
            reverse('elections:status', args=[self.election.pk]), {'action': 'declare'}
        )
        # Admins get the results link
        n = Notification.objects.get(recipient=admin2)
        self.assertIn('declared', n.title.lower())
        self.assertEqual(n.link, f'/elections/{self.election.pk}/results/')
        # Officer (teacher) gets the plain notification
        self.assertTrue(
            Notification.objects.filter(recipient=self.t_user, title__icontains='declared').exists()
        )
        self.assertFalse(
            Notification.objects.filter(recipient=self.admin).exists()
        )
