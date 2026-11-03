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
        self.election.ensure_vote_token()
        resp = self.client.post(
            reverse('vote_booth', args=[self.election.vote_token]), {'code': 'VOTERABC'}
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


class VotingStationLinkTests(TestCase):
    """Secure voting links: admin creates a link + teacher PIN; the teacher
    unlocks the device once, then students vote with voter codes (kiosk mode)."""

    def setUp(self):
        self.school = School.objects.create(
            name="Station School", code="VLK01", approval_status='APPROVED',
        )
        self.admin = User.objects.create_user(
            username="admin@vlk", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.t_user = User.objects.create_user(
            username="preside@vlk", password="password",
            role=User.Role.TEACHER, school=self.school,
        )
        self.officer = TeacherProfile.objects.create(
            user=self.t_user, school=self.school,
            first_name="Pat", last_name="Roller",
        )
        self.cat = GradeCategory.objects.create(name="Junior", code="JNR-V")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Form 2", sequence=2, category=self.cat,
        )
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="North",
        )
        self.election = Election.objects.create(
            school=self.school, title="Station Election",
            status=Election.Status.OPEN,
            voting_opens=timezone.now() - timedelta(hours=1),
            voting_closes=timezone.now() + timedelta(hours=1),
        )
        self.position = ElectionPosition.objects.create(
            school=self.school, election=self.election,
            name="School Captain", scope=ElectionPosition.Scope.SCHOOL, order=0,
        )
        cand_stu = Student.objects.create(
            school=self.school, first_name="Can", last_name="Didate",
            admission_number="VL1", grade=self.grade, stream=self.stream,
        )
        self.candidate = ElectionCandidate.objects.create(
            school=self.school, election=self.election,
            position=self.position, student=cand_stu,
            status=ElectionCandidate.Status.SHORTLISTED,
        )
        self.voters = [
            Student.objects.create(
                school=self.school, first_name=f'V{i}', last_name='Oter',
                admission_number=f'VL{i:03d}', grade=self.grade, stream=self.stream,
            ) for i in range(2, 5)
        ]
        self.codes = [
            VoterCode.objects.create(
                school=self.school, election=self.election,
                student=st, code=f"CODE{i:05d}",
            ) for i, st in enumerate(self.voters)
        ]

        # The station link (as if created by the admin)
        from elections.models import VotingLink
        self.link = VotingLink.objects.create(
            school=self.school, election=self.election,
            teacher=self.officer, label="Hall — iPad 1",
        )
        self.link.set_pin("246810")
        self.link.save(update_fields=['teacher_pin_hash'])
        self.station_url = f"/vote/{self.link.token}/"

    def test_create_link_mints_pin_once(self):
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse('elections:voting_link_create', args=[self.election.pk]),
            {'teacher': self.officer.pk, 'label': 'Library PC'},
        )
        link = self.election.voting_links.get(label='Library PC')
        self.assertRedirects(resp, reverse('elections:detail', args=[self.election.pk]),
                             fetch_redirect_response=False)
        pin = self.client.session.get(f'vlink_pin_{link.pk}')
        self.assertTrue(pin and pin.isdigit() and len(pin) == 6)
        self.assertTrue(link.check_pin(pin))
        # detail page shows the PIN once
        resp = self.client.get(reverse('elections:detail', args=[self.election.pk]))
        self.assertContains(resp, pin)
        resp = self.client.get(reverse('elections:detail', args=[self.election.pk]))
        self.assertNotContains(resp, 'Teacher PIN:')

    def test_pin_gate_unlocks_station(self):
        resp = self.client.post(self.station_url, {'act': 'unlock', 'pin': '246810'})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(self.client.session.get(f'vote_station_{self.link.pk}'))

    def test_wrong_pin_locks_after_five(self):
        for _ in range(5):
            self.client.post(self.station_url, {'act': 'unlock', 'pin': '000000'})
        resp = self.client.post(self.station_url, {'act': 'unlock', 'pin': '246810'})
        self.assertContains(resp, 'Too many wrong PINs')
        self.assertIsNone(self.client.session.get(f'vote_station_{self.link.pk}'))

    def test_paused_link_refuses_unlock(self):
        self.link.status = 'PAUSED'
        self.link.save()
        self.client.post(self.station_url, {'act': 'unlock', 'pin': '246810'})
        resp = self.client.get(self.station_url)
        self.assertContains(resp, 'paused')
        self.assertIsNone(self.client.session.get(f'vote_station_{self.link.pk}'))

    def test_kiosk_flow_two_students(self):
        """Teacher unlocks once → two students vote back-to-back."""
        self.client.post(self.station_url, {'act': 'unlock', 'pin': '246810'})

        for vc in self.codes[:2]:
            resp = self.client.post(self.station_url, {'act': 'code', 'code': vc.code})
            self.assertRedirects(
                resp, reverse('elections:ballot', args=[self.election.pk]))
            resp = self.client.post(
                reverse('elections:ballot', args=[self.election.pk]),
                {f'pos_{self.position.id}': str(self.candidate.pk)},
            )
            self.assertEqual(resp.status_code, 302)
            # done page links back to the station for the next voter
            done = self.client.get(reverse('elections:vote_done', args=[self.election.pk]))
            self.assertContains(done, 'Next Voter')

        self.assertEqual(Vote.objects.filter(election=self.election).count(), 2)
        self.assertTrue(
            VoterCode.objects.filter(election=self.election, is_used=True).count() == 2)

    def test_code_entry_blocked_when_locked(self):
        resp = self.client.post(
            self.station_url, {'act': 'code', 'code': self.codes[0].code})
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(self.client.session.get('vote_code_id'))

    def test_lock_ends_kiosk(self):
        self.client.post(self.station_url, {'act': 'unlock', 'pin': '246810'})
        self.client.post(self.station_url, {'act': 'lock'})
        resp = self.client.post(
            self.station_url, {'act': 'code', 'code': self.codes[0].code})
        self.assertIsNone(self.client.session.get('vote_code_id'))

    def test_staff_actions(self):
        self.client.force_login(self.admin)
        url = reverse('elections:voting_link_action',
                      args=[self.election.pk, self.link.pk])
        self.client.post(url, {'action': 'pause'})
        self.link.refresh_from_db()
        self.assertEqual(self.link.status, 'PAUSED')
        self.client.post(url, {'action': 'resume'})
        self.link.refresh_from_db()
        self.assertEqual(self.link.status, 'ACTIVE')
        self.client.post(url, {'action': 'reset_pin'})
        self.link.refresh_from_db()
        self.assertFalse(self.link.check_pin('246810'))
        new_pin = self.client.session.get(f'vlink_pin_{self.link.pk}')
        self.assertTrue(self.link.check_pin(new_pin))

    def test_election_closed_blocks_voting_not_unlock(self):
        self.election.voting_closes = timezone.now() - timedelta(minutes=5)
        self.election.save()
        self.client.post(self.station_url, {'act': 'unlock', 'pin': '246810'})
        resp = self.client.post(
            self.station_url, {'act': 'code', 'code': self.codes[0].code})
        self.assertContains(resp, 'not open')
        self.assertIsNone(self.client.session.get('vote_code_id'))


class ShareableBoothLinkTests(TestCase):
    """update2 §2 + §4: public shareable link (code-only) + admin-only management."""

    def setUp(self):
        self.school = School.objects.create(
            name="Booth School", code="BTH01", approval_status='APPROVED',
        )
        self.admin = User.objects.create_user(
            username="admin@bth", password="password",
            role=User.Role.ADMIN, school=self.school,
        )
        self.cat = GradeCategory.objects.create(name="Junior", code="JNR-B")
        self.grade = GradeDefinition.objects.create(
            school=self.school, name="Form 1", sequence=1, category=self.cat)
        self.stream = StreamDefinition.objects.create(
            school=self.school, grade=self.grade, name="East")
        self.election = Election.objects.create(
            school=self.school, title="Booth Election",
            status=Election.Status.OPEN,
            voting_opens=timezone.now() - timedelta(hours=1),
            voting_closes=timezone.now() + timedelta(hours=1))
        self.election.ensure_vote_token()
        self.pos = ElectionPosition.objects.create(
            school=self.school, election=self.election,
            name="Captain", scope=ElectionPosition.Scope.SCHOOL)
        cand = Student.objects.create(
            school=self.school, first_name="Cap", last_name="One",
            admission_number="B1", grade=self.grade, stream=self.stream)
        ElectionCandidate.objects.create(
            school=self.school, election=self.election, position=self.pos,
            student=cand, status=ElectionCandidate.Status.SHORTLISTED)
        voter = Student.objects.create(
            school=self.school, first_name="V", last_name="Oter",
            admission_number="B2", grade=self.grade, stream=self.stream)
        self.vc = VoterCode.objects.create(
            school=self.school, election=self.election,
            student=voter, code="BOOTHC0DE")
        self.url = f"/v/{self.election.vote_token}/"

    def test_booth_public_no_login(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'voter code')

    def test_booth_vote_once(self):
        resp = self.client.post(self.url, {'code': 'BOOTHC0DE'})
        self.assertEqual(resp.status_code, 302)
        self.client.post(reverse('elections:ballot', args=[self.election.pk]),
                         {f'pos_{self.pos.id}': str(
                             ElectionCandidate.objects.get(position=self.pos).pk)})
        self.vc.refresh_from_db()
        self.assertTrue(self.vc.is_used)
        # second use rejected
        resp = self.client.post(self.url, {'code': 'BOOTHC0DE'})
        self.assertContains(resp, 'already been used')

    def test_wrong_codes_lock_device(self):
        for _ in range(5):
            self.client.post(self.url, {'code': 'NOPE'})
        resp = self.client.post(self.url, {'code': 'BOOTHC0DE'})
        self.assertContains(resp, 'Too many wrong codes')
        self.assertIsNone(self.client.session.get('vote_code_id'))

    def test_disabled_link_403(self):
        self.election.vote_link_enabled = False
        self.election.save()
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 403)

    def test_regenerate_revokes_old_link(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('elections:vote_link_action', args=[self.election.pk]),
                         {'action': 'regenerate'})
        old = self.url
        resp = self.client.get(old)
        self.assertEqual(resp.status_code, 404)
        self.election.refresh_from_db()
        resp = self.client.get(f"/v/{self.election.vote_token}/")
        self.assertEqual(resp.status_code, 200)

    def test_toggle_off_blocks_voting(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('elections:vote_link_action', args=[self.election.pk]),
                         {'action': 'toggle'})
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_teacher_blocked_from_elections(self):
        t = User.objects.create_user(
            username="t@bth", password="x", role=User.Role.TEACHER,
            school=self.school)
        TeacherProfile.objects.create(
            user=t, school=self.school, first_name='Te', last_name='Acher')
        self.client.force_login(t)
        for url in ['list', 'detail']:
            args = [] if url == 'list' else [self.election.pk]
            resp = self.client.get(reverse(f'elections:{url}', args=args))
            self.assertEqual(resp.status_code, 302)  # bounced to dashboard
