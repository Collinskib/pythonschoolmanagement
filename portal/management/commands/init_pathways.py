import json
import os
from django.core.management.base import BaseCommand
from portal.models import Pathway, Track


class Command(BaseCommand):
    help = 'Initialize pathways and tracks from pathway_data.json'

    def handle(self, *args, **options):
        # Load pathway data
        data_path = os.path.join(os.path.dirname(__file__), '../../pathway_data.json')
        
        with open(data_path, 'r') as f:
            pathways_data = json.load(f)
        
        for pathway_data in pathways_data:
            pathway_name = pathway_data['pathway_name']
            pathway_code = pathway_data['pathway_code']
            compulsory_subjects = pathway_data['compulsory_subjects']
            tracks_data = pathway_data['tracks']
            
            # Create or get pathway
            pathway, created = Pathway.objects.update_or_create(
                code=pathway_code,
                defaults={
                    'name': pathway_name,
                    'description': json.dumps({'compulsory_subjects': compulsory_subjects})
                }
            )
            
            if created:
                self.stdout.write(self.style.SUCCESS(f'Created pathway: {pathway_name}'))
            else:
                self.stdout.write(self.style.SUCCESS(f'Updated pathway: {pathway_name}'))
            
            active_track_names = []
            # Create tracks for this pathway
            for track_data in tracks_data:
                track_name = track_data['track_name']
                suggested_subjects = track_data['subjects']
                
                track, track_created = Track.objects.update_or_create(
                    pathway=pathway,
                    name=track_name,
                    defaults={
                        'suggested_subjects': suggested_subjects
                    }
                )
                active_track_names.append(track_name)
                
                if track_created:
                    self.stdout.write(f'  Created track: {track_name}')
                else:
                    self.stdout.write(f'  Updated track: {track_name}')
            
            # Clean up old tracks for this pathway
            deleted_count, _ = Track.objects.filter(pathway=pathway).exclude(name__in=active_track_names).delete()
            if deleted_count > 0:
                self.stdout.write(self.style.WARNING(f'  Deleted {deleted_count} stale tracks for {pathway_name}'))
        
        self.stdout.write(self.style.SUCCESS('Successfully initialized pathways and tracks'))
