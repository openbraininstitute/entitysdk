"""Route handling."""

from entitysdk.exception import RouteNotFoundError
from entitysdk.models.core import Identifiable
from entitysdk.models.entity import Entity
from entitysdk.types import ID

# Mapping of entity type to api route name.
_ROUTES = {
    "AnalysisNotebookEnvironment": "analysis-notebook-environment",
    "AnalysisNotebookExecution": "analysis-notebook-execution",
    "AnalysisNotebookResult": "analysis-notebook-result",
    "AnalysisNotebookTemplate": "analysis-notebook-template",
    "BrainAtlas": "brain-atlas",
    "BrainAtlasRegion": "brain-atlas-region",
    "BrainRegion": "brain-region",
    "BrainRegionHierarchy": "brain-region-hierarchy",
    "Calibration": "calibration",
    "CellComposition": "cell-composition",
    "CellMorphology": "cell-morphology",
    "Circuit": "circuit",
    "Consortium": "consortium",
    "Contribution": "contribution",
    "Derivation": "derivation",
    "ElectricalCellRecording": "electrical-cell-recording",
    "ElectricalRecordingStimulus": "electrical-recording-stimulus",
    "EMCellMesh": "em-cell-mesh",
    "EMDenseReconstructionDataset": "em-dense-reconstruction-dataset",
    "EModel": "emodel",
    "Entity": "entity",
    "ETypeClassification": "etype-classification",
    "ETypeClass": "etype",
    "ExperimentalBoutonDensity": "experimental-bouton-density",
    "ExperimentalNeuronDensity": "experimental-neuron-density",
    "ExperimentalSynapsesPerConnection": "experimental-synapses-per-connection",
    "ExternalUrl": "external-url",
    "ExtracellularRecording": "extracellular-recording",
    "GenericDataset": "generic-dataset",
    "IonChannel": "ion-channel",
    "IonChannelModel": "ion-channel-model",
    "IonChannelModelingCampaign": "ion-channel-modeling-campaign",
    "IonChannelModelingConfig": "ion-channel-modeling-config",
    "IonChannelModelingConfigGeneration": "ion-channel-modeling-config-generation",
    "IonChannelModelingExecution": "ion-channel-modeling-execution",
    "IonChannelRecording": "ion-channel-recording",
    "License": "license",
    "MeasurementAnnotation": "measurement-annotation",
    "MeasurementLabel": "measurement-label",
    "MEModel": "memodel",
    "MEModelCalibrationResult": "memodel-calibration-result",
    "MTypeClassification": "mtype-classification",
    "MTypeClass": "mtype",
    "OpticalPhysiologyRecording": "optical-physiology-recording",
    "Organization": "organization",
    "Person": "person",
    "Publication": "publication",
    "ResearchLog": "research-log",
    "ScientificArtifactExternalUrlLink": "scientific-artifact-external-url-link",
    "ScientificArtifactPublicationLink": "scientific-artifact-publication-link",
    "SimulatableExtracellularRecordingArray": "simulatable-extracellular-recording-array",
    "Simulation": "simulation",
    "SimulationCampaign": "simulation-campaign",
    "SingleNeuronSimulation": "single-neuron-simulation",
    "SingleNeuronSynaptome": "single-neuron-synaptome",
    "SingleNeuronSynaptomeSimulation": "single-neuron-synaptome-simulation",
    "SimulationExecution": "simulation-execution",
    "SimulationGeneration": "simulation-generation",
    "SimulationResult": "simulation-result",
    "SkeletonizationCampaign": "skeletonization-campaign",
    "SkeletonizationConfig": "skeletonization-config",
    "SkeletonizationConfigGeneration": "skeletonization-config-generation",
    "SkeletonizationExecution": "skeletonization-execution",
    "Role": "role",
    "Species": "species",
    "SpikeReportFile": "spike-report-file",
    "Strain": "strain",
    "Subject": "subject",
    "TaskActivity": "task-activity",
    "TaskConfig": "task-config",
    "TaskResult": "task-result",
    "Validation": "validation",
    "ValidationResult": "validation-result",
    # CellMorphologyProtocol type for retrieving
    "CellMorphologyProtocol": "cell-morphology-protocol",
    # CellMorphologyProtocol types for registering
    "DigitalReconstructionCellMorphologyProtocol": "cell-morphology-protocol",
    "ModifiedReconstructionCellMorphologyProtocol": "cell-morphology-protocol",
    "ComputationallySynthesizedCellMorphologyProtocol": "cell-morphology-protocol",
    "PlaceholderCellMorphologyProtocol": "cell-morphology-protocol",
}


def get_route_name(entity_type: type[Identifiable]) -> str:
    """Get the base route for an entity type."""
    class_name = entity_type.__name__

    try:
        return _ROUTES[class_name]
    except KeyError as e:
        raise RouteNotFoundError(
            f"Route for entity type {class_name} not found in routes. "
            f"Existing routes: {sorted(_ROUTES.keys())}"
        ) from e


def get_version_endpoint(*, api_url: str) -> str:
    """Get the API endpoint returning the version."""
    return f"{api_url}/version"


def get_entities_endpoint(
    *,
    api_url: str,
    entity_type: type[Identifiable],
    entity_id: str | ID | None = None,
    admin: bool = False,
) -> str:
    """Get the API endpoint for an entity type."""
    route_name = get_route_name(entity_type)

    if admin:
        route_name = f"admin/{route_name}"

    endpoint = route_name if entity_id is None else f"{route_name}/{entity_id}"
    return f"{api_url}/{endpoint}"


def get_entity_derivations_endpoint(
    *,
    api_url: str,
    entity_type: type[Entity],
    entity_id: ID,
    admin: bool,
):
    """Get endpoint for entity derivations."""
    route_name = get_route_name(entity_type)

    if admin:
        route_name = f"admin/{route_name}"

    return f"{api_url}/{route_name}/{entity_id}/derived-from"


def get_assets_endpoint(
    *,
    api_url: str,
    entity_type: type[Identifiable],
    entity_id: str | ID,
    asset_id: str | ID | None = None,
    admin: bool = False,
) -> str:
    """Return the endpoint for the assets of an entity.

    Args:
        api_url: The base URL of the entitycore API.
        entity_type: The type of the entity.
        entity_id: The ID of the entity.
        asset_id: The ID of the asset.
        admin: If true route is prefixed by admin, e.g. /admin/entity

    Returns:
        The endpoint for the assets of an entity.
    """
    base_url = get_entities_endpoint(
        api_url=api_url, entity_type=entity_type, entity_id=entity_id, admin=admin
    )
    asset_path = "assets" if asset_id is None else f"assets/{asset_id}"
    return f"{base_url}/{asset_path}"


def multipart_upload_initiate_endpoint(
    *,
    api_url: str,
    entity_id: str | ID,
    entity_type: type[Entity],
    admin: bool,
):
    """Return multipart upload initiate upload."""
    base_url = get_entities_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        entity_id=entity_id,
        admin=admin,
    )
    return f"{base_url}/assets/multipart-upload/initiate"


def multipart_upload_complete_endpoint(
    *,
    api_url: str,
    entity_id: str | ID,
    entity_type: type[Entity],
    asset_id: str | ID,
    admin: bool,
):
    """Return multipart upload complete endpoint."""
    base_url = get_entities_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        entity_id=entity_id,
        admin=admin,
    )
    return f"{base_url}/assets/{asset_id}/multipart-upload/complete"


def multipart_upload_initiate_endpoint_directory(
    *,
    api_url: str,
    entity_id: str | ID,
    entity_type: type[Entity],
    admin: bool,
):
    """Return multipart upload initiate upload for directories."""
    base_url = get_entities_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        entity_id=entity_id,
        admin=admin,
    )
    return f"{base_url}/assets/directory/multipart-upload/initiate"


def add_files_endpoint_directory(
    *,
    api_url: str,
    entity_id: str | ID,
    entity_type: type[Entity],
    asset_id: str | ID,
) -> str:
    """Return the endpoint that adds files to an existing directory asset.

    entitycore exposes this on the user route. The caller needs write access to the entity.
    """
    base_url = get_assets_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        entity_id=entity_id,
        asset_id=asset_id,
        admin=False,
    )
    return f"{base_url}/directory/add"


def multipart_upload_complete_endpoint_directory(
    *,
    api_url: str,
    entity_id: str | ID,
    entity_type: type[Entity],
    asset_id: str | ID,
    admin: bool,
):
    """Return multipart upload complete endpoint for directories."""
    base_url = get_entities_endpoint(
        api_url=api_url,
        entity_type=entity_type,
        entity_id=entity_id,
        admin=admin,
    )
    return f"{base_url}/assets/{asset_id}/directory/multipart-upload/complete"
