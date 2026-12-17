from app.main import create_app
from tests.line_fixtures import configuration
from tests.postgres_fixtures import state_settings
from tests.verified_role_fixtures import verified_deployment

INCREMENT_API = '/api/v1/integrations/pdm/files'
CUTTING_API = '/api/v1/cutting'


def catalog_app(tmp_path, postgres_state, *, auto_import=False):
    source = tmp_path / 'fo'
    versions = source / 'P001' / 'GEN'
    versions.mkdir(parents=True)
    (versions / 'file_A.gen').write_bytes(b'GEN A')
    (versions / 'file_B.gen').write_bytes(b'GEN B')
    settings = state_settings(configuration(tmp_path, real=auto_import, file_database_enabled=auto_import,
        file_source_key='cutting-production', file_source_mode='local',
        file_source_local_root=str(source)), postgres_state)
    return create_app(verified_deployment(settings), initialize_pdm_catalog=auto_import)


def incremental_update(**details):
    return {'request_id': 'pdm-update-19', 'files': [
        {'operation': 'update', 'project_id': 'P001', 'document_id': 'D001', 'old_version_id': 'V1',
         'new_version_id': 'V2', 'version': 'V1', 'file_path': 'P001/GEN/file_B.gen', **details},
    ]}
