(function () {
  "use strict";

  var canvas = document.getElementById("holdings-pie");
  var dataBlock = document.getElementById("pie-data");
  if (!canvas || !dataBlock) { return; }
  var pie = JSON.parse(dataBlock.textContent);
  // Colours live in the stylesheet (the legend swatches), so legend and slices always agree.
  var swatches = document.querySelectorAll(".pie-legend .swatch");
  var colors = Array.prototype.map.call(swatches, function (swatch) {
    return window.getComputedStyle(swatch).backgroundColor;
  });

  new window.Chart(canvas, {
    type: "pie",
    data: {
      labels: pie.slices.map(function (slice) { return slice.label; }),
      datasets: [{
        // Number() is for slice size only; every shown figure is a server-formatted string.
        data: pie.slices.map(function (slice) { return Number(slice.value); }),
        backgroundColor: colors
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            label: function (item) { return pie.slices[item.dataIndex].tooltip; }
          }
        }
      }
    }
  });
})();
