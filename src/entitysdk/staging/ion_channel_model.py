"""Staging functions for Single-Cell."""

import logging
import math
from pathlib import Path

from entitysdk import Client
from entitysdk.downloaders.ion_channel_model import download_ion_channel_mechanism
from entitysdk.models.ion_channel_model import IonChannelModel
from entitysdk.staging.memodel import (
    create_circuit_config,
    create_node_sets_file,
    create_nodes_file,
)
from entitysdk.types import MorphologyFormat
from entitysdk.utils.filesystem import create_dir

L = logging.getLogger(__name__)

DEFAULT_CIRCUIT_CONFIG_FILENAME = "circuit_config.json"

# enough for NEURON to compute a stable soma area; multiples of 4 make it jump with the radius
SOMA_OUTLINE_POINTS = 10

HOC_TEMPLATE = """
{{load_file("stdrun.hoc")}}
{{load_file("import3d.hoc")}}

begintemplate cell
  public init, morphology, geom_nseg_fixed, geom_nsec, getCell, getCCell, setCCell, gid
  public channel_seed, channel_seed_set
  public clear
  public soma, dend, apic, axon
  create soma[1], dend[1], apic[1], axon[1]
  public nSecAll, nSecSoma, nSecAxonalOrig
  public CellRef
  objref this, CellRef, segCounts

  public all, somatic
  objref all, somatic


obfunc getCell(){{
        return this
}}

obfunc getCCell(){{
	return CellRef
}}
proc setCCell(){{
       CellRef = $o1
}}

//-----------------------------------------------------------------------------------------------

/*!
 * When clearing the model, the circular reference between Cells and CCells must be broken so the
 * entity watching reference counts can work.
 */
proc clear() {{ localobj nil
    CellRef = nil
}}


proc init(/* args: morphology_dir, morphology_name */) {{
  all = new SectionList()
  somatic = new SectionList()

  //For compatibility with BBP CCells
  CellRef = this

  forall delete_section()

  gid = $1

  if(numarg() >= 3) {{
    load_morphology($s2, $s3)
  }} else {{
    load_morphology($s2, "soma.asc")
  }}

  geom_nseg()
  indexSections()
  insertChannel()
  biophys()

  // Initialize channel_seed_set to avoid accidents
  channel_seed_set = 0
  // Initialize random number generators
  re_init_rng()
}}

/*!
 * Assign section indices to the section voltage value.  This will be useful later for serializing
 * the sections into an array.  Note, that once the simulation begins,
 * the voltage values will revert to actual data again.
 *
 * @param $o1 Import3d_GUI object
 */
proc indexSections() {{ local index
    access soma {{
        v(0.0001) = 0
    }}
}}

proc load_morphology(/* morphology_dir, morphology_name */) {{localobj morph, import, sf, extension
  strdef morph_path
  sprint(morph_path, "%s/%s", $s1, $s2)
  sf = new StringFunctions()
  extension = new String()
  sscanf(morph_path, "%s", extension.s)

  morph = new Import3d_Neurolucida3()
  morph.quiet = 1
  morph.input(morph_path)

  import = new Import3d_GUI(morph, 0)
  import.instantiate(this)
}}

proc insertChannel() {{
  forsec this.somatic {{
    {insert_channel}
  }}
}}

proc biophys() {{
  forsec CellRef.somatic {{
    {biophys}
  }}
}}

proc re_init_rng() {{localobj sf
    strdef full_str, name

    sf = new StringFunctions()

    if(numarg() == 1) {{
        // We received a third seed
        channel_seed = $1
        channel_seed_set = 1
    }} else {{
        channel_seed_set = 0
    }}
}}

/*
 * Iterate over the section and compute how many segments should be allocate to
 * each.
 */
proc geom_nseg_fixed(/* chunkSize */) {{ local secIndex, chunkSize
  chunkSize = $1
  soma area(.5) // make sure diam reflects 3d points
  secIndex = 0
  forsec all {{
    nseg = 1 + 2*int(L/chunkSize)
    segCounts.x[secIndex] = nseg
    secIndex += 1
  }}
}}

proc geom_nseg() {{
  this.geom_nsec() //To count all sections
  //TODO: geom_nseg_fixed depends on segCounts which is calculated by
  //  geom_nsec.  Can this be collapsed?
  this.geom_nseg_fixed(40)
  this.geom_nsec() //To count all sections
}}

/*
 * Count up the number of sections
 */
proc geom_nsec() {{ local nSec
  nSecAll = 1
  nSecSoma = 1
  nSecAxonalOrig = 0

  segCounts = new Vector()
  segCounts.resize(nSecAll)
  nSec = 0
  forsec all {{
    segCounts.x[nSec] = nseg
    nSec += 1
  }}
}}

endtemplate cell
"""


# -- staging / creating sonata file functions -- #
def create_simple_soma_morphology(output_file: Path, radius: float = 10.0):
    """Create a simple round soma morphology file in ASC format.

    The outline is a 10-point circle because NEURON imports a square one unreliably: the soma
    area jumps between about 0.6 and 1.1 times that of a sphere as the radius changes.

    Args:
        output_file (Path): Path to the output morphology file.
        radius (float): Radius of the soma in microns.
    """
    lines = [
        '("CellBody"\n',
        "  (Color Red)\n",
        "  (CellBody)\n",
    ]
    # go once around the circle in equal steps
    for i in range(SOMA_OUTLINE_POINTS):
        angle = 2 * math.pi * i / SOMA_OUTLINE_POINTS
        x = radius * math.cos(angle)
        y = radius * math.sin(angle)
        lines.append(f"  ( {x:.6f} {y:.6f} 0 {radius} )\n")
    lines.append(")\n")

    output_file.write_text("".join(lines), encoding="utf-8")


def find_conductance_or_max_permeability_name(entity) -> str | None:
    """Find the conductance or the maximum permeability parameter name in an IonChannelModel.

    Args:
        entity (IonChannelModel): The ion channel model entity.
    """
    return entity.conductance_name or entity.max_permeability_name


def create_hoc_file(client, ion_channel_model_data, subdir_mech, subdir_hoc) -> Path:
    """Create a hoc file for a single compartment cell with specified ion channel models.

    Args:
        client (Client): Entity SDK client.
        ion_channel_model_data (dict): Dictionary with ion channel model IDs
            and conductance values.
        subdir_mech (Path): Path to the mechanisms directory.
        subdir_hoc (Path): Path to the hoc directory.
    """
    mechanisms = []
    parameters = {}
    for icm_dict in ion_channel_model_data.values():
        # download mod files
        icm_entity = client.get_entity(entity_type=IonChannelModel, entity_id=icm_dict["id"])
        download_ion_channel_mechanism(client, icm_entity, subdir_mech)

        # get data for hoc file
        mechanisms.append(icm_entity.nmodl_suffix)
        if "conductance" in icm_dict:
            conductance_name = find_conductance_or_max_permeability_name(icm_entity)
            if conductance_name is not None:
                parameters[f"{conductance_name}_{icm_entity.nmodl_suffix}"] = icm_dict[
                    "conductance"
                ]
            else:
                L.warning(
                    "Could not find conductance parameter name for ion channel model "
                    f"{icm_entity.name} (ID: {icm_entity.id}). Skipping conductance value."
                )

    # write hoc file
    hoc_dst = subdir_hoc / "cell.hoc"
    hoc_dst.write_text(
        HOC_TEMPLATE.format(
            insert_channel="\n    ".join([f"insert {mech}" for mech in mechanisms]),
            biophys="\n    ".join([f"{param} = {value}" for param, value in parameters.items()]),
        )
    )

    return hoc_dst


def stage_sonata_from_config(
    client: Client,
    ion_channel_model_data: dict,
    output_dir: Path,
    radius: float = 10.0,
    threshold_current: float = 0.0,
    holding_current: float = 0.0,
):
    """Generate SONATA single cell circuit structure from a IonChannelModelSimulationConfig.

    Args:
        client (Client): Entity SDK client.
        ion_channel_model_data (dict): Dictionary with ion channel model IDs
            and conductance (or max permeability) values.
        output_dir (str or Path): Path to the output 'sonata' folder.
        radius (float): Radius of the soma in microns.
        threshold_current (float): Threshold current.
        holding_current (float): Holding current.
    """
    subdirs = {
        "hocs": output_dir / "hocs",
        "mechanisms": output_dir / "mechanisms",
        "morphologies": output_dir / "morphologies",
        "network": output_dir / "network",
    }
    for path in subdirs.values():
        create_dir(path)

    # Create morphology file
    morph_dst = subdirs["morphologies"] / "soma.asc"
    create_simple_soma_morphology(output_file=morph_dst, radius=radius)

    # create BPO cell model
    hoc_dst = create_hoc_file(
        client,
        ion_channel_model_data,
        subdirs["mechanisms"],
        subdirs["hocs"],
    )

    nodes_file = output_dir / "network" / "nodes.h5"
    node_sets_file = output_dir / "node_sets.json"
    create_nodes_file(
        hoc_file=hoc_dst,
        morph_file=morph_dst,
        output_file=nodes_file,
        threshold_current=threshold_current,
        holding_current=holding_current,
        template_name="cell",
        mtype="GEN_mtype",
        etype="GEN_etype",
    )

    morphology_format = MorphologyFormat(morph_dst.suffix.removeprefix("."))
    output_file = output_dir / DEFAULT_CIRCUIT_CONFIG_FILENAME
    create_circuit_config(
        output_file=output_file,
        nodes_file=nodes_file,
        node_sets_file=node_sets_file,
        morphology_dirs={morphology_format: subdirs["morphologies"]},
        hocs_dir=subdirs["hocs"],
    )
    create_node_sets_file(output_file=node_sets_file)

    L.debug(f"SONATA single cell circuit created at {output_dir}")

    L.info("Circuit for ion channel model simulation staged at %s", output_file)

    return output_file
