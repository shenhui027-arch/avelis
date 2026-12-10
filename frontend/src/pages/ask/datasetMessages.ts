/** Layout for a saved chart or a local preview using the analysis catalog. */
export function datasetMessages(surfaceId: string, components: { component: string; kind?: string }[]) {
  const leaves = components.map(node => ({ id: node.component.replace(/^Dataset/, "").toLowerCase(), ...node }));
  return [{
    version: "1.0",
    createSurface: {
      surfaceId, catalogId: "avelis:analysis:v1",
      components: [{ id: "root", component: "AnalysisColumn", children: leaves.map(node => node.id) }, ...leaves],
    },
  }];
}
