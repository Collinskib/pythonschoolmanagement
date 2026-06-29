"""
Management command to populate the official Kenyan CBE curriculum
for senior secondary (Grade 10-12) with pathways, tracks, and subjects.
"""
from django.core.management.base import BaseCommand
from portal.models import Pathway, Track, GradeCategory
import json

# Official Kenyan CBE Curriculum Structure
CBE_CURRICULUM = [
    {
        "pathway_code": "STEM",
        "pathway_name": "STEM",
        "compulsory_subjects": [
            "English",
            "Kiswahili (or Kenya Sign Language)",
            "Community Service Learning (CSL)",
            "Physical Education"
        ],
        "tracks": [
            {
                "track_name": "Pure Sciences",
                "subjects": ["Mathematics", "Advanced Mathematics", "Physics", "Chemistry", "Biology"]
            },
            {
                "track_name": "Applied Sciences",
                "subjects": ["Agriculture", "Computer Science / ICT", "Home Science"]
            },
            {
                "track_name": "Technical & Engineering Studies",
                "subjects": ["Aviation Technology", "Building & Construction", "Electrical Technology", "Metalwork", "Power Mechanics", "Woodwork"]
            },
            {
                "track_name": "Careers & Technology Studies",
                "subjects": ["Data & Statistics", "Marine & Fisheries Technology", "Media Technology"]
            }
        ]
    },
    {
        "pathway_code": "SOCIAL_SCIENCES",
        "pathway_name": "Social Sciences",
        "compulsory_subjects": [
            "English",
            "Kiswahili (or Kenya Sign Language)",
            "Community Service Learning (CSL)",
            "Physical Education"
        ],
        "tracks": [
            {
                "track_name": "Humanities and Business Studies",
                "subjects": ["History and Citizenship", "Geography", "Business Studies", "Christian Religious Education (CRE)", "Islamic Religious Education (IRE)", "Hindu Religious Education (HRE)"]
            },
            {
                "track_name": "Languages and Literature",
                "subjects": ["Literature in English", "Fasihi ya Kiswahili", "French", "German", "Arabic", "Mandarin Chinese", "Indigenous Languages"]
            }
        ]
    },
    {
        "pathway_code": "ARTS_SPORTS",
        "pathway_name": "Arts and Sports Science",
        "compulsory_subjects": [
            "English",
            "Kiswahili (or Kenya Sign Language)",
            "Community Service Learning (CSL)",
            "Physical Education"
        ],
        "tracks": [
            {
                "track_name": "Sports Track",
                "subjects": ["Sports and Recreation", "Physical Education & Sports Training"]
            },
            {
                "track_name": "Arts Track (Visual and Performing Arts)",
                "subjects": ["Fine Arts", "Music and Dance", "Theatre and Film Studies"]
            }
        ]
    }
]


class Command(BaseCommand):
    help = 'Populate the Kenyan CBE curriculum with pathways, tracks, and subjects'

    def add_arguments(self, parser):
        parser.add_argument('--clear', action='store_true', help='Clear existing pathways and tracks before populating')

    def handle(self, *args, **options):
        if options['clear']:
            Track.objects.all().delete()
            Pathway.objects.all().delete()
            self.stdout.write(self.style.SUCCESS('✓ Cleared existing pathways and tracks'))

        # Populate pathways and tracks
        for pathway_data in CBE_CURRICULUM:
            pathway_code = pathway_data['pathway_code']
            pathway_name = pathway_data['pathway_name']
            compulsory_subs = pathway_data['compulsory_subjects']
            tracks_data = pathway_data['tracks']

            # Create or get pathway
            pathway, created = Pathway.objects.get_or_create(
                code=pathway_code,
                defaults={
                    'name': pathway_name,
                    'description': f'CBE Pathway: {pathway_name}'
                }
            )
            status = 'Created' if created else 'Already exists'
            self.stdout.write(f'  {status}: {pathway.name}')

            # Store compulsory subjects in pathway description or a new field
            if created or not pathway.description:
                pathway.description = json.dumps({
                    'compulsory_subjects': compulsory_subs,
                    'pathway': pathway_name
                })
                pathway.save()

            # Create tracks
            for track_data in tracks_data:
                track_name = track_data['track_name']
                track_subjects = track_data['subjects']

                track, track_created = Track.objects.get_or_create(
                    pathway=pathway,
                    name=track_name,
                    defaults={
                        'description': f'Track within {pathway_name}',
                        'suggested_subjects': track_subjects
                    }
                )
                
                # Update suggested_subjects if track already exists
                if not track_created and track.suggested_subjects != track_subjects:
                    track.suggested_subjects = track_subjects
                    track.save()
                
                track_status = 'Created' if track_created else 'Updated'
                self.stdout.write(f'    {track_status}: {track.name}')
                self.stdout.write(f'      Subjects: {", ".join(track_subjects)}')

        self.stdout.write(self.style.SUCCESS('\n✓ CBE Curriculum populated successfully!'))
