(function () {
  "use strict";

  var COLOR = "#1f5fbf";
  var HOLLOW_FILL = "#ffffff";
  var canvas = document.getElementById("networth-chart");
  var changeLine = document.getElementById("change");
  var buttons = document.querySelectorAll(".ranges button");
  var chart = null;

  function groupThousands(digits) {
    return digits.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  }

  function formatNumber(value, places) {
    var fixed = Math.abs(value).toFixed(places);
    var parts = fixed.split(".");
    var text = groupThousands(parts[0]) + (parts.length > 1 ? "." + parts[1] : "");
    return (value < 0 && Number(fixed) !== 0 ? "-" : "") + text;
  }

  function formatMoney(value) {
    return formatNumber(value, 2) + " " + canvas.dataset.currency;
  }

  function formatDate(milliseconds) {
    return new Date(milliseconds).toISOString().slice(0, 10);
  }

  function showChange(change) {
    changeLine.className = "change";
    if (!change) {
      changeLine.textContent = "Change: not enough data in this range";
      return;
    }
    var amount = Number(change.amount);
    var text = "Change over range: " + (amount > 0 ? "+" : "") + formatMoney(amount);
    if (change.percent !== null) {
      var percent = Number(change.percent);
      text += " (" + (percent > 0 ? "+" : "") + formatNumber(percent, 2) + "%)";
    }
    if (!change.complete) {
      text += " - incomplete: some amounts had no exchange rate";
    }
    changeLine.textContent = text;
    changeLine.classList.add(amount >= 0 ? "up" : "down");
  }

  function draw(series) {
    var points = series.points.map(function (point) {
      return { x: Date.parse(point.date + "T00:00:00Z"), y: Number(point.total), complete: point.complete };
    });
    var data = {
      datasets: [{
        label: "Net worth (" + series.currency + ")",
        data: points,
        borderColor: COLOR,
        backgroundColor: COLOR,
        tension: 0,
        pointRadius: 4,
        pointBackgroundColor: function (context) {
          var point = context.raw;
          return point && !point.complete ? HOLLOW_FILL : COLOR;
        },
        pointBorderColor: COLOR,
        pointBorderWidth: 2
      }]
    };
    if (chart) {
      chart.data = data;
      chart.update();
      return;
    }
    chart = new window.Chart(canvas, {
      type: "line",
      data: data,
      options: {
        responsive: true,
        maintainAspectRatio: false,
        parsing: false,
        scales: {
          x: {
            type: "linear",
            ticks: { callback: function (value) { return formatDate(value); }, maxTicksLimit: 8 }
          },
          y: { ticks: { callback: function (value) { return formatNumber(value, 0); } } }
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              title: function (items) { return formatDate(items[0].parsed.x); },
              label: function (item) {
                var text = formatMoney(item.parsed.y);
                return item.raw.complete ? text : text + " (incomplete: a rate is missing)";
              }
            }
          }
        }
      }
    });
  }

  function load(range) {
    buttons.forEach(function (button) {
      button.classList.toggle("active", button.dataset.range === range);
    });
    fetch(canvas.dataset.seriesUrl + "?range=" + encodeURIComponent(range))
      .then(function (response) {
        if (!response.ok) { throw new Error("HTTP " + response.status); }
        return response.json();
      })
      .then(function (series) {
        showChange(series.change);
        draw(series);
      })
      .catch(function (error) {
        changeLine.className = "change down";
        changeLine.textContent = "Could not load the chart (" + error.message + ")";
      });
  }

  buttons.forEach(function (button) {
    button.addEventListener("click", function () { load(button.dataset.range); });
  });
  load(canvas.dataset.range);
})();
